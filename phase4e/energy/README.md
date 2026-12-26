# 4E · Thử giảm chi phí chiếu cặp chi tiết trong Energy

Các thử nghiệm dùng bản sao riêng của mã nguồn và cùng trình chạy
[replay CPU](../cpu/README.md). Thư viện sinh ra chứa hàm đo riêng,
không được ghép với population. Không sửa header dùng chung.

```bash
python -m unittest phase4e.energy.test_energy
python -m phase4e.energy.replay runs/d45s223/finish/223/finish \
  --reference /path/to/4d/solver/cutting/native --out runs/energy4e \
  --arms ref,base,floor,memo,both,proof --levels 48 --seeds 223,317 \
  --reps 3 --jobs 2 --workers 11
```

Đối chứng `ref` dùng nguồn 4D tại f1def0a và `base` dùng nguồn hiện tại.
Chỉ các nhánh mới được chèn đoạn mã trong thư mục này sau khi tạo bản sao.
Tên thư mục kết quả phải mới. `builds.json` lưu mã băm trước và sau khi chèn.

* **floor**. Tính trước cận dưới của giá trị nội suy phía trái, dùng khi
  tọa độ tương đối x không âm. Với mỗi đoạn, hàm chỉ số theo y không giảm
  vì bảng ô không giảm và một đoạn đã bị bỏ qua ở y nhỏ sẽ vẫn bị bỏ qua
  ở y lớn hơn. Gọi chính hàm chỉ số ở hai đầu khoảng nới rộng. Nếu chưa
  chứng minh được một đầu thì mở rộng phía đó đến mép miền. Nội suy trên
  mỗi đoạn đơn điệu nên chỉ cần tính giá trị phía thấp bằng cùng biểu thức
  số thực. Khi −x nhỏ hơn chặt cận này, điều kiện bên trái chắc chắn qua.
  Hoãn tìm chỉ số đoạn bên trái đến lúc thực sự phải tính phép chiếu bên đó.
  Chỉ áp dụng trong miền đã xét. Chi phí tạo cận tăng theo số đoạn.
* **memo**. Lưu trạng thái chồng lấn và vector hiệu chỉnh của từng cặp
  trong danh sách near. Chỉ dùng lại khi dx và dy khớp từng bit, kể cả
  dấu của số 0. Xóa cùng danh sách khi dựng lại. Luôn tính lại trọng số,
  tổng năng lượng và gradient theo đúng thứ tự cũ. Đánh đổi bằng bộ nhớ
  trên mỗi cặp và một phép so sánh.
* **both** kết hợp hai cách. **proof** chạy cả hai và tính lại bằng phép
  chiếu gốc cho từng cặp qua bộ lọc hộp. Sai kết quả trong hoặc ngoài,
  hay sai một bit của vector khi có chồng lấn, sẽ dừng lần chạy.
  Không dùng tốc độ của proof để chọn phương án.

Kiểm thử riêng bao gồm mép ô, ranh giới đoạn, bậc ngang, tọa độ cách một
đơn vị biểu diễn số thực, hai hướng xoay, thay trọng số và dựng lại near.
Trong `report.json`, kiểm tra toàn bộ `matched` trước khi so `speedup` với
ref và `vs_base` với base. Thời gian là của style 14 cho cùng lượng công
việc sau một lượt làm nóng. Thử nghiệm này chưa đo thời gian giải cả đơn,
chất lượng U hay chi phí khởi tạo lạnh.

## Cặp EPGo cho chương trình giải đơn

Cần cặp CPU do `phase4c.build` tạo, đúng phiên bản GCC và lệnh `nm`.
Chạy từ gốc repo trên Linux, trong thư mục kết quả có sẵn các tệp mốc 45 giây.

```bash
python -m unittest phase4e.energy.test_pair
python -m phase4e.energy.pair runs/d45s223/finish/223/finish
python -m phase4e.energy.pair runs/d45s223/finish/223/finish --check --output runs/epgo-check.json
```

Tệp `phase4e/energy/pair.py` tạo thư mục mới `pairs4c/epgo`. Chỉ hai header
`profile.hpp` và `relax.hpp` của bản sao được sửa theo nhánh both, không
chèn bộ đo replay. Huấn luyện GCC cho libcutting bằng đúng hàm
`phase4e.pgo.train` trên 228, IN51 và Z80252 theo thứ tự đó. Mỗi đơn dùng
ảnh chụp giây 45, seed 941, style 14, 24 vòng và Escape 4D bật.
Biên dịch lại libpopulation với cờ tối ưu CPU cũ, không thêm PGO.

**Cặp này có bố trí Profile riêng.** Giữ cả thư mục, không trộn một thư viện
của epgo với cpu, pgo hoặc biến thể khác. Hàm
`phase4e.energy.pair.validate(Path("pairs4c/epgo"))` đối chiếu mã gốc với
cặp CPU, tái tạo nội dung mong đợi của toàn bộ cây nguồn riêng, kiểm tra
cờ biên dịch, mã băm thư viện, hồ sơ GCC, dữ liệu huấn luyện, tập tên hàm C
và kích thước, độ căn chỉnh của bảy kiểu dùng chung do GCC ghi khi biên dịch.
`source` trong pair.json là mã băm gốc và `private_source` là mã băm sau biến
đổi. Giữ cặp CPU và các tệp .class để kiểm tra lại.

`--check` nạp riêng từng cặp trong tiến trình mới, chạy hai thế hệ CPU
population rồi dùng lại bảng hình học từ phía libcutting ở style 11.
So đầu ra của cả hai bước với CPU trên ba đơn huấn luyện và kiểm tra hình
học sau style 11. Sau đó gọi lại `phase4e.pgo.replay` với hai seed 223 và
317 cho 11 đơn, 48 vòng style 14, một lượt nóng và ba lượt đo. So mã băm
tọa độ và cả bốn bộ đếm ABI phát hành, yêu cầu checker chấp nhận. Nếu có
`pairs4c/pgo`, chương trình kiểm tra nó và thêm vào cùng phép đo.

Đọc `summary.all` trên 22 cặp, `trained` trên 6 và `held_out` trên 16.
`speedup` so với CPU, `vs_pgo` so với PGO nếu có. Cả hai dùng tỷ số tổng
thời gian trung vị. `median_vs_pgo` là trung vị của các tỷ số theo cặp.
Không dùng các số này làm hệ số tăng tốc cho toàn bộ đơn. Tắt bằng cách
chọn lại cặp CPU nguyên vẹn.
