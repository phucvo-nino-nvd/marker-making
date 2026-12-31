# Tiếp tục tối ưu thời gian trên main mới

Nếu mục tiêu là kết quả 11 đơn chung kết, bắt đầu tại [Cutting Plan](CUTTING_PLAN.md). Nếu đầu vào có chiều dài cố định và cần tối ưu CUDA, bắt đầu tại [kiểm toán A100](AUDIT.md). Hai đường chạy có tiêu chí và bộ dữ liệu riêng.

## Prompt có thể giao cho Codex hoặc Claude

Sao chép cả khối dưới đây. Người nhận có thể bổ sung giới hạn thiết bị và thời gian của nhóm.

```text
Bạn đang làm việc trên phucvo-nino-nvd/marker-making. Mục tiêu là tìm được
nghiệm hợp lệ tốt hơn trong cùng thời gian, hoặc đạt chất lượng cũ sớm hơn.
Hãy đọc quy tắc của repo và trao đổi với tôi bằng tiếng Việt.

1. Xác minh bản đang chạy
Kiểm tra git status, git remote, git rev-parse HEAD và phiên bản origin/main.
Giữ nguyên thay đổi của thành viên khác. Nếu main đã đổi, ghi SHA và diff
các file ảnh hưởng trước khi chọn mốc đo. Dùng worktree riêng cho nghiên cứu.
Đọc gpu_research/README.md, AUDIT.md, CUTTING_PLAN.md và benchmarks/.
Nếu chưa có các tệp trên main, mở nhánh của PR bàn giao hoặc yêu cầu đường dẫn.
Không dùng số đo trong hồ sơ cũ làm số đo cho code mới.

2. Xác định đúng đường chạy
- W, L, pieces đi qua Rust và có thể dùng CUDA. Đọc solver/build.rs,
  solver/src/engine/slices/slots.rs, solver/src/contact/outline/gpu.rs và
  solver/cuda/{launch.cpp,slots.cu,compress.cu}. Xác minh đường gọi thật bằng
  log của tiến trình. Ghi rõ lần bỏ qua gate, fallback và kết quả được giữ.
- W, order, pieces đi qua solver/cutting. Xem __main__.py, planner.py,
  master.py, explore.py, native/ và checker.py. Từ main 6da3181 có đường
  CUDA cho Cutting Plan, tách biệt với slots.cu của bài tấm cố định.
  Theo dấu B3/B2 trong planner.py, cooperate.py, strip.py và transfer.py.
  Với GPU hãy đọc device.py, population.py, native/population/kernel.cu và
  fragment.cu. Ghi số lô CUDA hoàn tất, gpu_layouts, thời gian cấp quyền
  và trường hợp chuyển về CPU. Cờ --device gpu tự nó chưa đủ làm bằng chứng.
- Không cộng hoặc so trực tiếp số bộ trên tấm cố định với phần trăm vải
  của đơn hàng. Thử nghiệm CPU 85,657117% thuộc một bản nghiên cứu riêng.

3. Thiết kế phép đo trước khi viết lại
Trình kế hoạch ngắn có giả thuyết, chi phí, tiêu chí giữ hoặc loại và
phương án quay lại. Xin duyệt trước khi thay kiến trúc, dùng tài nguyên
tính phí hoặc gửi thay đổi lên repo. Không cần khóa dịch vụ để đọc mã.
Dùng cùng commit, đầu vào, seed, giới hạn, số tiến trình và số luồng giữa
A và B. Ghi rõ phần nào được tính giờ, đặc biệt khởi tạo, chờ, kiểm lại và
ghi JSON. Đo thời gian theo đồng hồ ngoài, giữ checkpoint hợp lệ trước hạn.
Nếu máy có sẵn dữ liệu, so các bản ghi cùng SHA-256, loại mẫu trùng giữa
sàng lọc và xác nhận. Chạy A/A trước, sau đó A/B và B/A. Giữ cả ca thua.

4. Với bài tấm cố định
Dùng e0903e7 làm mốc lịch sử. Dùng main hiện tại làm đối chứng cho thay đổi
mới. Chạy bộ test generator trước. Nếu hash CUDA đã khác, xem diff và kiểm
tra lại biến đổi nguồn trước khi cập nhật hash. Không bỏ chốt kiểm tra.
Trên A100, tách thời gian chờ gate, tạo context, truyền dữ liệu, kernel,
đồng bộ và xử lý kết quả. Dùng CUDA Events cho replay và đồng hồ host cho
toàn lượt. Không đồng nhất thời gian gọi GPU với độ bận của thiết bị.
Ưu tiên kiểm tra tại sao nghiệm nén không được giữ. Ghi số lần thử, vượt
ràng buộc, được checker chấp nhận, cải thiện và được lưu. Xem xét giảm chi
phí khởi tạo nếu mốc mới cho thấy chi phí đủ lớn. Đừng giữ context qua gate
khi chưa chứng minh tính đúng trong chế độ nhiều tiến trình.
Cache slots từng đạt 1,0666× trên replay, chỉ khoảng 0,025% thời gian tổng
theo ước tính cố định khối lượng. Triton field chiếm dưới 0,1% thời gian
kernel nén ở phép đo cũ. Hãy tính lợi ích tối đa có thể trước khi viết DSL.
Nếu chọn collisions, kiểm tra tính lặp lại của atomicAdd FP32 và sai khác
A/A ở cả 1, 256, 2.048 bước. Chặn thay đổi sai kết quả. Không nới dung sai.
Đo replay slots bằng so sánh từng byte. Sau đó chạy solver cùng thời hạn,
đối chiếu số bộ, diện tích thừa, timeout và số nghiệm đã lưu. Tách chạy
đơn và chạy nhiều tiến trình. Ghi cả thời gian đạt cùng số bộ lần đầu.

5. Với Cutting Plan
Đọc những gì đồng đội vừa cập nhật và kiểm tra các cải tiến nào đã có sẵn.
Đối chiếu docs/results/orders/b3-600.json, b2-3600.json và summary.json.
Ở 6da3181, B3 đạt 87,627025% ở 600 giây. Mốc gộp 88,170844% dùng nguồn
B3 600 giây và B2 3.600 giây, thêm thời gian ghép. Đo lại đúng 600 giây
từ đầu trên main. Tách B3, B2, ghép và CUDA để thấy lợi ích từng phần.
Đo riêng số bố cục thử mỗi giây, thời gian checker, sinh mix, giải số lớp,
xếp lại ở mép phải và ghi phương án. Ưu tiên marker có chiều dài nhân số
lớp lớn. Dùng 9968 để kiểm tra ca bất lợi, dev3 để kiểm tra đơn một cỡ,
rồi xác nhận đủ 11 đơn, không tối ưu theo tên file.
Dùng seed 223, xoay tự do 0°/180°, ba phương án khác nhau, không tự thêm
trần bàn hoặc số lớp. Lưu mốc 10, 30, 60, 120, 300, 600 giây trong một
phiên mỗi đơn. Chấm JSON đã xuất bằng checker nguyên bản và kiểm hình học
độc lập. Báo số đơn hợp lệ trước, sau đó U gộp, tổng mét, số sơ đồ và
thời điểm xuất. Tách dev3 khi trình bày kết quả 10 đơn chính.
Mục tiêu là vượt baseline mạnh nhất đo cùng điều kiện trong 600 giây thực
hoặc đạt mức tương đương sớm hơn, giữ 11/11 đơn và 33/33 phương án hợp lệ.

6. Cách ra quyết định
Chỉ thay một yếu tố mỗi lượt. Tách agent đo hiệu năng, sửa thuật toán và
kiểm chứng độc lập nếu cần. Không để benchmark tranh CPU/GPU với các bài
kiểm nặng khác. Chỉ đề nghị bật mặc định khi lợi ích toàn solver lặp lại,
không giảm chất lượng và không thay đổi điều kiện hợp lệ.
Bàn giao bảng A/A, A/B, SHA code và đầu vào, lệnh tái tạo, các ca hỏng,
chi phí, giới hạn đo, thay đổi giữ/loại và đề xuất tiếp theo. Không đưa
token, UUID, địa chỉ máy, log môi trường hoặc output riêng tư vào Git.
```

## Bắt đầu nhanh

- [Lệnh kiểm tra và đóng gói A100](README.md)
- [Các biến thể CUDA](candidates/README.md) và [replay](harness/README.md)
- [Thử nghiệm Triton](dsl/README.md) và [notebook Colab](notebooks/README.md)
- [Số liệu GPU](benchmarks/a100.json) và [sáu mốc Cutting Plan](benchmarks/cutting-plan.json)
