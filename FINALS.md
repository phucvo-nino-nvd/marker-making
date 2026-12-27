# Resonance · Cutting Plan

Web app lập kế hoạch cắt theo đơn và xếp rập trên khổ vải lấy từ JSON. Tất cả phép tính chạy cục bộ. [Giấy phép bộ giải](solver/LICENSE)

## Chạy trên Linux

Đã thử với Python 3.12, trình dịch C++20 và CPU x86-64 có AVX2, FMA và BMI1. Chuẩn bị các thư viện trước khi tắt mạng. Các lệnh sau thực hiện từ thư mục gốc.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./build-finals.sh
CUDA_VISIBLE_DEVICES="" PORT=8000 .venv/bin/python frontend/server.py
```

Mở [Cutting Plan](http://127.0.0.1:8000) trên cùng máy. Máy chủ chỉ lắng nghe ở 127.0.0.1. Có thể đổi PORT nếu cổng bận. Trang [sơ loại](http://127.0.0.1:8000/prelim) được giữ riêng và cần binary `nest` của vòng trước để tính.

- Lệnh `./build-finals.sh` tạo `solver/target/release/marker-nest`. Để bật **Tối ưu sâu** và **Xoay mọi góc** trên web, cài Rust và Cargo rồi dùng `./build-finals.sh --large-sets`. Lệnh này tạo thêm `strip`, `librows.so` và `turn`. Máy chủ báo `large_sets: true` ở `/api/info` khi có cả `strip` và `librows.so`, báo `any_rotation: true` và `any_angles: true` khi có `turn`. Để đổi thư mục xuất, đặt `FINAL_LIB_DIR` thành cùng một đường dẫn tuyệt đối khi biên dịch và khi chạy. Trang sơ loại dùng chương trình riêng `solver/target/release/nest`.
- `host.sh` tự biên dịch với `--large-sets` và mở đường hầm HTTPS công khai. Chỉ dùng lệnh này khi muốn chia sẻ ứng dụng qua mạng.
- Chọn **Mở tệp** hoặc kéo thả JSON. Các tệp trong `data/final/*.json` hiện thành mẫu khi khởi động lại máy chủ. Có thể lấy tệp từ [kho dữ liệu BTC](https://github.com/miqua2308/dataset-FinalHackathon/tree/988dae4f34e2b957d261f9e8d6a05b55343dd400) theo quyền được cấp. Không cần có sẵn dữ liệu mẫu để giải đơn tải lên.

## Nén theo hàng

Cài Rust và Cargo để biên dịch phần nén. Chạy hai lệnh sau từ thư mục gốc với tệp JSON của đơn cần giải.

```bash
./build-finals.sh --large-sets
.venv/bin/python -m solver input.json order.json --report report.json --large-sets --seed 1 --seconds 300
```

Khi đặt thời gian từ 30 giây, chế độ này dành 55% thời gian còn lại để tạo và nén sơ đồ theo hàng. Chọn **Toàn đơn** và **Tối ưu sâu** trên web hoặc gửi `"large_sets": true` tới `/api/plan`. Chế độ này không áp dụng khi tính một sơ đồ hoặc giác lại. Nếu đã đặt góc riêng, bộ giải bỏ qua bước nén theo hàng và báo lý do. Bộ giải kiểm tra từng phương án và giữ lại kết quả có hiệu suất cao nhất, kể cả bản xem trước. Dùng `--max-length-mm` để giới hạn chiều dài bàn.

## Thao tác

1. Kiểm tra khổ vải và số lượng từng cỡ. Chọn **Toàn đơn** để khớp chính xác số sản phẩm hoặc **Một sơ đồ** để thử một phối cỡ nhập tay hay do máy gợi ý.
2. Chọn chiều hướng. `fixed` giữ nguyên, `set` cùng góc trong một bộ, `free` riêng từng chi tiết. Ở chế độ **Tự do**, có thể đặt trước góc 0° hoặc 180° cho mọi bản sao của một chi tiết. Có thể nhập riêng số lớp mỗi bàn, số bộ mỗi sơ đồ và chiều dài bàn bằng mm. Để trống từng ô để tự đề xuất.
3. Bắt đầu tính. Xem phương án có U cao nhất và các lựa chọn khác. Nút dừng giữ bản đã kiểm gần nhất nếu có. Khi giới hạn quá chặt, ứng dụng có thể chỉ tìm được ít hơn ba phương án và sẽ cảnh báo. Một lần tìm thất bại chưa chứng minh đơn vô nghiệm.
   Mục **8 chỉ tiêu** liệt kê đủ tám chỉ tiêu của đề, sáu bước lập kế hoạch và bảng kiểm tra hợp lệ của phương án đang xem. Nút **Kiểm tra tệp kết quả JSON** đối chiếu một tệp đã xuất với đơn đang mở, theo chiều hướng và giới hạn đang chọn.
4. Chọn sơ đồ để xem, kéo hoặc khóa chi tiết rồi giác lại. Bổ sung đủ chi tiết, xử lý cảnh báo trước khi xuất. Tải JSON toàn đơn, bản vẽ SVG của sơ đồ đang chọn và báo cáo HTML để lưu hoặc in. JSON một sơ đồ chỉ đại diện cho một lớp, cần kiểm với đúng phối cỡ.

Thời gian mặc định của solver là 15 giây. Máy chủ và CLI nhận tối đa 600 giây cho mỗi đơn theo ngân sách của nhóm. Có thể giảm giới hạn máy chủ qua `FINAL_WEB_SECONDS`, điều chỉnh số yêu cầu đồng thời qua `FINAL_PARALLEL` (mặc định 2). Khi nhận lượt giải, đồng hồ của worker web bắt đầu từ trước khi tạo tiến trình. Dành một phần nhỏ của quỹ để kiểm tra, ghi tệp và thu hồi tài nguyên. Kết quả đầu có thể xem sớm, thời gian thực còn có khởi tạo, đợi hàng, kiểm tra, truyền và hiển thị. Bộ giải dùng seed mặc định 1 và tối đa 16 luồng tìm kiếm mỗi đơn, tùy tập CPU của tiến trình. Khi đo 16 lõi vật lý, dùng `taskset` để chọn một CPU logic trên mỗi lõi, với tập lõi riêng cho từng đơn đang chạy.

Tải kết quả trước khi tắt dịch vụ. Máy chủ xóa thư mục của từng tác vụ sau hai giờ kể từ lúc kết thúc và xóa toàn bộ thư mục tạm khi dừng bằng Ctrl+C hoặc SIGTERM.

Với `/api/plan` và `/api/check`, có thể gửi trường `angles` khi `rotation` là `free` hoặc `any`. Chế độ `free` chỉ nhận số nguyên 0 hoặc 180. Ví dụ, `"angles": [{"size":"S","piece_id":"R1","angle":180},{"piece_id":"R2","angle":0}]` đặt R1 cỡ S ở 180° và R2 mọi cỡ ở 0°. Bỏ `size` hoặc đặt `null` để chọn mọi cỡ có chi tiết đó. Giữ nguyên kiểu chuỗi hoặc số của mã chi tiết. Mỗi cặp cỡ và mã chỉ được đặt một lần. Gửi cùng quy định khi kiểm tra kết quả.

## Xoay mọi góc · ngoài đề

**Tệp xuất ở chế độ này không đáp ứng quy định của vòng Chung kết. Không dùng để nộp bài.** Đề chỉ cho phép góc 0° và 180° trong ba chế độ `fixed`, `set` và `free`.

Chọn **Xoay mọi góc** để thử nghiệm toàn đơn hoặc một sơ đồ. API nhận `"rotation": "any"` và trả về `"outside_brief": true` khi giải. Bộ giải giữ đúng các góc đặt trước. Với các chi tiết còn lại, bộ giải thử 0° và 180° nếu có thể, sau đó thử xoay theo cạnh rập và dùng Sparrow để thu ngắn sơ đồ. Sơ đồ dùng nhiều vải được ưu tiên. Mỗi lần cải thiện đều được kiểm tra trước khi hiển thị. Nếu thiếu `turn`, máy chủ cảnh báo và chỉ thử 0° hoặc 180° cho các chi tiết chưa đặt góc.

Có thể đặt góc riêng cho từng chi tiết từ 0° đến dưới 360°, tính ngược chiều kim đồng hồ. Ví dụ, `"angles": [{"size":"S","piece_id":"FR","angle":90},{"size":"S","piece_id":"BK","angle":37.5}]` áp dụng cho mọi bản sao FR và BK cỡ S. Các cỡ khác vẫn được xoay tự do. Nếu chi tiết vượt khổ vải ở góc đã chọn, ứng dụng báo mã chi tiết, cỡ và góc.

Khi giác lại ở chế độ này, dùng `constraints` để khóa từng bản sao và bỏ trường `angles`. Góc trong `score.angles` và `constraints[].angle` cũng tính từ 0° đến dưới 360°. Tọa độ khóa `x`, `y` là góc dưới bên trái của khung bao sau khi xoay. Khi giác lại, phần mềm giữ nguyên các chi tiết đã khóa vị trí và chỉ thử 0° hoặc 180° cho các chi tiết còn lại nếu chúng vừa bàn ở hai góc này. Bản chỉnh tay hợp lệ được giữ nếu giác lại không tiết kiệm vải hơn.

```bash
.venv/bin/python -m solver data/final/9968.json thu-nghiem.json --rotation any --seconds 30
.venv/bin/python final_checker.py data/final/9968.json thu-nghiem.json --rotation any
```

Bộ kiểm đối chiếu các đỉnh theo đúng thứ tự, dùng một phép xoay và tịnh tiến duy nhất cho mỗi chi tiết. Sai số mỗi đỉnh tối đa 0,01 mm. Không được lật hoặc co giãn rập.

## Cách chọn sơ đồ

Khi giải toàn đơn trên CPU, ứng dụng thử tách cỡ, ghép bộ, đổi cách xếp hoặc chia bàn trải để có ba phương án khác nhau ngay từ bản xem trước. Trong [bộ giải toàn đơn](solver/), OR-Tools CP-SAT tìm kế hoạch phối cỡ và số lớp. Lõi C++ xếp chi tiết và nén các sơ đồ. Ứng dụng kiểm tra lại kết quả bằng `final_checker.py` rồi giữ tối đa ba phương án khác nhau theo hiệu suất. Nhãn `Tối ưu toàn đơn` và `Tối ưu sơ đồ` cho biết phạm vi tối ưu của từng phương án.

Chạy `python -m solver` để xuất theo định dạng ứng dụng hoặc `python -m solver.run` để xuất các kế hoạch và SVG qua dòng lệnh. Ứng dụng dùng CPU, xuất bản xem trước ngay khi có thể và gọi bộ tìm kiếm toàn đơn nếu còn ít nhất 5 giây. Bộ giải gợi ý phối cỡ, giữ cả các khóa của từng bản sao khi giác lại và chấm từng phương án bằng `final_checker.py`.

## Dòng lệnh và kiểm tra tệp xuất

Dùng tệp đầu vào, tệp kết quả và tệp báo cáo khác nhau. Có thể thay đường dẫn mẫu dưới đây bằng đơn mới. Nếu chưa có dữ liệu BTC, dùng tệp giả lập [one-size.json](test/fixtures/one-size.json) với phối cỡ một sơ đồ chỉ có M.

```bash
.venv/bin/python -m solver data/final/9968.json order.json --report report.json \
  --rotation set --max-layers 60 --max-sets 6 --max-length-mm 7600 --seconds 15
.venv/bin/python final_checker.py data/final/9968.json order.json \
  --rotation set --max-layers 60 --max-sets 6 --max-length-mm 7600

.venv/bin/python -m solver data/final/9968.json marker.json \
  --mix '{"S":2,"M":1,"L":1}' --rotation free --seconds 5
.venv/bin/python final_checker.py data/final/9968.json marker.json \
  --mix '{"S":2,"M":1,"L":1}' --rotation free
```

Bỏ `--mix` và dùng `--task marker` cùng `--report` để xem phối cỡ đề xuất. Kết quả nguyên bản chỉ gồm `markers` và `placements`, mỗi chi tiết mỗi bản sao một dòng trên sơ đồ, không nhân tọa độ theo số lớp. Báo cáo riêng giữ phương án, giới hạn và số đo. Mã thoát 0 của checker xác nhận tệp hợp lệ theo quy ước của `final_checker.py`. Cần đối chiếu nếu BTC công bố bộ kiểm riêng.

## Kiểm thử cục bộ

```bash
export CUDA_VISIBLE_DEVICES="" PYTHONPATH="$PWD" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
.venv/bin/python -m unittest discover -s test -p 'test_cutting.py' -v
.venv/bin/python -m unittest discover -s test -p 'test_final*.py' -v
```

Kiểm thử trình duyệt cần Playwright và Chromium.
