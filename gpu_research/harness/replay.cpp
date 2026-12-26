// Standalone offline replay. Only trusted local fixtures from this ABI are supported.
#include <cuda.h>
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iomanip>
#include <map>
#include <stdexcept>
#include <sstream>
#include <vector>
namespace fs = std::filesystem;
using std::string;

static void require(bool ok, const string &reason) {
    if (!ok) throw std::runtime_error(reason);
}
static void check(CUresult rc, const char *what) {
    if (rc != CUDA_SUCCESS) {
        const char *reason = nullptr;
        cuGetErrorString(rc, &reason);
        throw std::runtime_error(string(what) + " failed: " +
                                 (reason ? reason : std::to_string(rc)));
    }
}
#define GPU(x) check(x, #x)

struct Stamp {
    CUevent a, b;
};
struct Trace {
    std::vector<Stamp> stamps;
    std::vector<const char *> labels;
    bool plain = false;
    size_t launched = 0;
    void prepare(size_t count) {
        labels.resize(count);
        while (stamps.size() < (plain ? 1 : count)) {
            Stamp s{};
            GPU(cuEventCreate(&s.a, CU_EVENT_DEFAULT));
            GPU(cuEventCreate(&s.b, CU_EVENT_DEFAULT));
            stamps.push_back(s);
        }
        launched = 0;
    }
    void clear() {
        for (auto &s : stamps) {
            GPU(cuEventDestroy(s.a));
            GPU(cuEventDestroy(s.b));
        }
        stamps.clear();
    }
} trace;
static CUmodule active_module = nullptr;

template <typename Fn, typename... Args>
static CUresult timed_launch(const char *label, Fn launch, Args... args) {
    const size_t index = trace.launched++;
    trace.labels.at(index) = label;
    const auto &s = trace.stamps[trace.plain ? 0 : index];
    if (!trace.plain || index == 0)
        GPU(cuEventRecord(s.a, nullptr));
    CUresult rc = launch(args...);
    if (rc == CUDA_SUCCESS && (!trace.plain || trace.launched == trace.labels.size()))
        GPU(cuEventRecord(s.b, nullptr));
    return rc;
}
#include "replay.inc"
#undef CHECK
#undef LOAD

struct Reader {
    std::ifstream in;
    uint64_t fingerprint = 14695981039346656037ULL;
    explicit Reader(const fs::path &p) : in(p, std::ios::binary) {
        require(bool(in), "cannot open " + p.string());
    }
    void bytes(void *ptr, size_t n) {
        char *p = static_cast<char *>(ptr);
        require(bool(in.read(p, n)), "truncated input");
        for (size_t i = 0; i < n; ++i)
            fingerprint = (fingerprint ^ static_cast<unsigned char>(p[i])) * 1099511628211ULL;
    }
    template <typename T> void read(std::vector<T> &a, size_t n) {
        a.resize(n);
        bytes(a.data(), n * sizeof(T));
    }
};
struct Batch {
    bool slots;
    SlotBatch s{};
    Params p{};
    std::vector<Interval> init;
    std::vector<int> lengths;
    std::vector<Form> forms;
    std::vector<Section> sections;
    std::vector<Pick> order;
    std::vector<Result> placements;
    std::vector<Outline> shapes;
    std::vector<Vec2> vertices;
    std::vector<Pose> input, best;
    std::vector<Pair> pairs;
    std::vector<Score> scores;
    uint64_t fingerprint;
    explicit Batch(const fs::path &file, int steps) {
        Reader r(file);
        char magic[8];
        r.bytes(magic, sizeof magic);
        slots = string(magic, 8) == "IUSLOT01";
        if (slots) {
            r.bytes(&s, sizeof s);
            require(s.rows >= 1 && s.rows <= 2048 && s.capacity >= 1 && s.capacity <= 192 &&
                    s.layouts >= 1 && s.layouts <= 384 && s.objects >= 1 && s.objects <= 1536 &&
                    s.variants >= 1 && s.variants <= 1024 && s.spans >= 1 && s.spans <= 1048576,
                    "invalid slot dimensions");
            size_t rows = s.rows * (s.solid ? 2 : 1);
            r.read(init, rows * s.capacity);
            r.read(lengths, rows);
            r.read(forms, s.variants);
            r.read(sections, s.spans);
            r.read(order, s.layouts * s.objects);
            placements.resize(order.size());
        } else {
            require(string(magic, 8) == "IUCOMP01", "unknown input magic");
            r.bytes(&p, sizeof p);
            require(p.kinds >= 1 && p.kinds <= 512 && p.points >= 1 && p.points <= 1000000 &&
                    p.pieces >= 1 && p.pieces <= 4096 && p.pairs >= 1 && p.pairs <= 250000 &&
                    p.lanes >= 1 && p.lanes <= 64 && p.steps >= 1 && p.steps <= 32768 &&
                    p.cells >= 0 && p.cells <= 32000000, "invalid compression dimensions");
            if (steps) p.steps = steps;
            r.read(shapes, p.kinds);
            r.read(vertices, p.points);
            r.read(input, p.pieces);
            r.read(pairs, p.pairs);
            for (const Outline &u : shapes)
                require(u.first >= 0 && u.count >= 0 && u.first <= p.points - u.count &&
                        u.points >= 0 && u.samples >= 0 && u.points <= p.points - u.samples &&
                        u.nx >= 0 && u.ny >= 0 && u.offset >= 0 &&
                        int64_t(u.nx) * u.ny <= p.cells - u.offset, "bad outline index");
            for (const auto &a : input)
                require(a.kind >= 0 && a.kind < p.kinds, "bad pose kind");
            for (const auto &ij : pairs)
                require(ij.i >= 0 && ij.j >= 0 && ij.i < p.pieces && ij.j < p.pieces, "bad pair");
            best.resize(p.lanes * p.pieces);
            scores.resize(p.lanes);
        }
        require(r.in.peek() == EOF, "trailing fixture data");
        fingerprint = r.fingerprint;
    }
    size_t max_launches() const {
        return slots ? 1 + (s.objects + 11) / 12 : 2 + 2 * p.steps;
    }
    Stats run() {
        // The field launch is omitted for an all-circle batch with no SDF.
        trace.prepare(max_launches() - size_t(!slots && p.cells == 0));
        Stats st{};
        constexpr float budget = std::numeric_limits<float>::infinity();
        int rc = slots ?
            iu_slots(nullptr, nullptr, &s, init.data(), lengths.data(), forms.data(), sections.data(),
                     order.data(), placements.data(), budget, &st) :
            iu_compress(nullptr, nullptr, &p, shapes.data(), vertices.data(), input.data(), pairs.data(),
                        best.data(), scores.data(), budget, &st);
        if (rc > 0) check(CUresult(rc), ("replay.inc:" + std::to_string(st.line)).c_str());
        require(rc == 0, "launcher returned " + std::to_string(rc));
        require(st.steps == (slots ? s.objects : p.steps), "incomplete work");
        require(trace.launched == trace.labels.size(), "unexpected launch count");
        return st;
    }
    void save(const fs::path &file) const {
        std::ofstream f(file, std::ios::binary);
        f.exceptions(std::ios::badbit | std::ios::failbit);
        f.write(slots ? "IUSLOT01" : "IUCOMP01", 8);
        f.write(reinterpret_cast<const char *>(&fingerprint), 8);
        if (slots) {
            f.write(reinterpret_cast<const char *>(&s), sizeof s);
            f.write(reinterpret_cast<const char *>(placements.data()), placements.size()*sizeof(Result));
        } else {
            f.write(reinterpret_cast<const char *>(&p), sizeof p);
            f.write(reinterpret_cast<const char *>(best.data()), best.size()*sizeof(Pose));
            f.write(reinterpret_cast<const char *>(scores.data()), scores.size()*sizeof(Score));
        }
        f.close();
    }
};

static string quoted_string(const string &value) {
    std::ostringstream os;
    for (unsigned char c : value) require(c >= 32, "control character in file name");
    os << std::quoted(value);
    return os.str();
}
template <typename T> static void print_map(const std::map<string,T> &m) {
    const char *sep = "";
    std::cout << "{";
    for (const auto &entry : m) {
        std::cout << sep << quoted_string(entry.first) << ":" << entry.second;
        sep = ",";
    }
    std::cout << "}";
}
static void report(const Batch &b, const fs::path &file, int repeat, const Stats &st) {
    const auto &events = trace.stamps;
    const size_t n = trace.launched;
    require(n > 0, "no kernel launches");
    CUevent last = events[trace.plain ? 0 : n - 1].b;
    GPU(cuEventSynchronize(last));
    float total;
    GPU(cuEventElapsedTime(&total, events[0].a, last));
    std::map<string, double> times;
    std::map<string, int> counts;
    double sum = 0;
    for (size_t i = 0; i < n; ++i) {
        const char *label = trace.labels[i];
        ++counts[label];
        if (trace.plain) continue;
        float ms;
        GPU(cuEventElapsedTime(&ms, events[i].a, events[i].b));
        times[label] += ms;
        sum += ms;
    }
    if (b.slots)
        require(counts["prepare_slots"] == 1 && counts["fill_slots"] == (b.s.objects + 11) / 12,
                "wrong slot launch count");
    else
        require(counts["initialize"] == 1 && counts["collisions"] == b.p.steps &&
                counts["update"] == b.p.steps && counts["field"] == int(b.p.cells > 0),
                "wrong compression launch count");
    std::cout << std::setprecision(10)
              << "{\"case\":" << quoted_string(file.filename().string())
              << ",\"input_id\":\"" << std::hex << b.fingerprint << std::dec
              << "\",\"kind\":\"" << (b.slots ? "slots" : "compress")
              << "\",\"repeat\":" << repeat << ",\"steps\":" << st.steps
              << ",\"workspace_bytes\":" << st.workspace << ",\"total_ms\":" << total
              << ",\"kernel_sum_ms\":";
    if (trace.plain) std::cout << "null,\"plain\":true";
    else std::cout << sum;
    std::cout << ",\"wall_ms\":" << st.elapsed_ms;
    if (b.slots)
        std::cout << ",\"rows\":" << b.s.rows << ",\"layouts\":" << b.s.layouts
                  << ",\"objects\":" << b.s.objects;
    else
        std::cout << ",\"lanes\":" << b.p.lanes << ",\"pieces\":" << b.p.pieces
                  << ",\"pairs\":" << b.p.pairs << ",\"cells\":" << b.p.cells;
    std::cout << ",\"kernel_ms\":";
    print_map(times);
    std::cout << ",\"launches\":";
    print_map(counts);
    std::cout << "}" << std::endl;
}

int main(int argc, char **argv) try {
    fs::path input, fatbins, out;
    int warmup = 1, repeat = 5, steps = 0;
    bool inspect = false;
    for (int i = 1; i < argc; ++i) {
        string flag(argv[i]);
        if (flag == "--plain") {
            trace.plain = true;
            continue;
        }
        if (flag == "--inspect") {
            inspect = true;
            continue;
        }
        require(++i < argc, "value missing for " + flag);
        string value(argv[i]);
        if (flag == "--input") input = value;
        else if (flag == "--fatbins") fatbins = value;
        else if (flag == "--out") out = value;
        else if (flag == "--warmup") warmup = std::stoi(value);
        else if (flag == "--repeat") repeat = std::stoi(value);
        else if (flag == "--steps") steps = std::stoi(value);
        else throw std::runtime_error("unexpected option " + flag);
    }
    require(!input.empty() && (inspect || (!fatbins.empty() && !out.empty())),
            "usage: replay --input DIR_OR_FILE [--inspect | --fatbins DIR --out NEW_DIR] "
            "[--warmup 1] [--repeat 5] [--steps N] [--plain]");
    require(warmup >= 0 && warmup <= 1000 && repeat >= 1 && repeat <= 10000 &&
            steps >= 0 && steps <= 32768, "parameters outside supported bounds");
    std::vector<fs::path> files;
    if (fs::is_directory(input)) {
        for (const auto &entry : fs::directory_iterator(input))
            if (entry.is_regular_file() && entry.path().extension() == ".iug")
                files.push_back(entry.path());
        std::sort(files.begin(), files.end());
    } else files.push_back(input);
    require(!files.empty(), "no .iug files found");
    if (inspect) {
        for (const auto &file : files) {
            Batch batch(file, steps);
            std::cout << file.filename() << " " << std::hex << batch.fingerprint << std::dec
                      << " max_launches=" << batch.max_launches() << std::endl;
        }
        return 0;
    }
    require(!fs::exists(out) || (fs::is_directory(out) && fs::is_empty(out)),
            "output directory must be new or empty");
    GPU(cuInit(0));
    int count, major, minor;
    GPU(cuDeviceGetCount(&count));
    require(count == 1, "expose exactly one reserved GPU via CUDA_VISIBLE_DEVICES");
    CUdevice dev;
    GPU(cuDeviceGet(&dev, 0));
    GPU(cuDeviceGetAttribute(&major, CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MAJOR, dev));
    GPU(cuDeviceGetAttribute(&minor, CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MINOR, dev));
    require(major == 8 && minor == 0, "expected an SM80 GPU");
    CUcontext ctx;
    GPU(cuDevicePrimaryCtxRetain(&ctx, dev));
    GPU(cuCtxSetCurrent(ctx));
    fs::create_directories(out);
    for (const auto &file : files) {
        Batch b(file, steps);
        fs::path module = fatbins / (b.slots ? "slots.fatbin" : "compress.fatbin");
        GPU(cuModuleLoad(&active_module, module.c_str()));
        for (int i = -warmup; i < repeat; ++i) {
            Stats st = b.run();
            if (i < 0) continue;
            b.save(out / (file.filename().string() + "." + std::to_string(i) + ".bin"));
            report(b, file, i, st);
        }
        GPU(cuModuleUnload(active_module));
    }
    trace.clear();
    GPU(cuDevicePrimaryCtxRelease(dev));
    return 0;
} catch (const std::exception &e) {
    std::cerr << "replay: " << e.what() << std::endl;
    return 1;
}
