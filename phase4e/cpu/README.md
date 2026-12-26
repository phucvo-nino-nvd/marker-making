# Đo CPU của style 14 trên cùng lượng công việc

Từ thư mục gốc trên Linux, `--reference` trỏ đến bản giải nén nguyên gốc của
`solver/cutting/native` tại `f1def0a`. Chương trình đối chiếu mã Git của từng
tệp C++ sau khi chuẩn hóa xuống dòng. Cả hai phía dùng `IU_C_CPU`.
Dùng thư mục kết quả mới cho từng lệnh.

```sh
python -m unittest -v phase4e.cpu.test_escape phase4d.test_escape
python -m phase4e.cpu.replay runs/d45s223/finish/223/finish \
  --reference /path/to/4d/solver/cutting/native --out runs/replay4e \
  --levels 48 --seeds 223,317 --reps 3 --jobs 2 --workers 11
```

Mặc định bật `IU_D_ESCAPE=1` và bỏ `IU_E_ESCAPE`. Chạy thêm với
`--escape off` để đối chiếu khi tắt. Có thể thu hẹp bằng
`--arms ref,base,profile`. Chọn CPU qua `taskset` và giới hạn số tiến trình
bằng `--workers`. Kết quả phản ánh thời gian của từng lần tìm kiếm khi
nhiều đơn có thể cùng dùng CPU và bộ nhớ đệm trên máy.

* Từ `*/45.json`, chọn sơ đồ có `length_mm × layers` lớn nhất của ứng viên
  đầu tiên sau khi kiểm tra hợp lệ. Băm tệp đơn hàng và ảnh chụp. Chạy lại
  từ cùng tọa độ, seed và số vòng tối đa. Hủy phép đo nếu quá 120 giây,
  lỗi native hoặc checker bác bỏ. Chỉ đo bên trong `iu_search`, tính cả
  khởi tạo Search và ghi kết quả, dừng đồng hồ trước khi chép RNG.
* Mỗi cặp đơn và seed dùng bảng hình học mới cho mỗi cấu hình, làm nóng
  một lượt và đảo thứ tự giữa các lượt đo. Kiểm tra tọa độ theo từng byte,
  trạng thái cuối của toàn bộ `mt19937_64`, số probe, cặp, profile và lần
  tính Energy ở cả lượt nóng và lượt đo so với bản gốc tương ứng.
* `report.json` có số liệu từng lượt. Chỉ báo tốc độ khi đủ toàn bộ cặp hợp lệ.
  Hệ số bằng tổng thời gian trung vị của đối chứng chia tổng thời gian
  trung vị của cấu hình. Báo thêm trung vị của từng tỷ số. Hai thống kê
  này có thể khác đáng kể khi số chi tiết chênh lệch.
* `builds.json` ghi lệnh, phiên bản và mã băm. Các thư viện riêng chỉ phục
  vụ phép đo. **Không ghép với libpopulation** hay trỏ campaign vào đây.
  Các hàm đọc số liệu và vùng stats mở rộng chỉ được chèn vào bản sao.
  ABI của thư viện dùng thực tế và cách ghép hai thư viện [4C](../../phase4c/CPU.md)
  được giữ nguyên.

## Đối chứng và giả thuyết

| Tên | Điểm khác với base |
|---|---|
| ref | Mã gốc 4D, cùng GCC và cờ chuẩn |
| base | Mã 4E không bật tối ưu mới, GCC -O3 |
| profile | Thêm đồng hồ lồng nhau và bộ đếm sự kiện |
| stress | `-DIU_E_STRESS` giữ hai vector và đổi chỗ khi hủy phép thử |
| ring | `-DIU_E_RING` tái sử dụng tám cặp vector của L-BFGS |
| avx2 | Chỉ thêm `-mavx2 -ffp-contract=off`, đối chứng cho load |
| load | Trên avx2, `-DIU_E_LOAD_AVX2` lọc bốn hộp theo x, xét lại lần lượt theo chỉ số tăng |
| all | Trên avx2, bật cả stress, ring, load |
| clang | Clang++ -O3, tắt gộp phép nhân và cộng |
| native | GCC `-march=native -ffp-contract=off` |
| lto | GCC `-flto` trên một translation unit |
| pgo | GCC huấn luyện trên chính 11 sơ đồ, seed riêng 941, tối đa 24 vòng |

Các biến `GXX`, `CLANGXX` chọn tệp thực thi. Thiếu Clang hoặc AVX2 sẽ
ghi `skipped`. PGO yêu cầu có tệp .gcda và báo lỗi nếu thiếu dữ liệu khi
biên dịch lại. Seed huấn luyện riêng vẫn dùng chung đơn với phép đo.

Bản `profile` ghi `calls`, `inclusive_ns`, `exclusive_ns` cho mỗi phạm vi.
Thời gian riêng bằng toàn bộ khoảng đo trừ các phạm vi con trực tiếp.
Tổng thời gian riêng phải đúng bằng khoảng ngoài cùng. Để biết phần
Energy, cộng `energy_solve`, `energy_eval` và `rebuild` theo thời gian riêng.
Tương tự, tổng cho load gồm `load_reset`, `load_trial`, `rollback`.
Các số cộng dồn gồm mọi lượt đo, bỏ lượt làm nóng. `overhead_pct` so với
base giúp phát hiện sai lệch do đo. Thời gian gọi đồng hồ và tăng bộ đếm
có thể ảnh hưởng khác nhau từng phạm vi. Thử tốc độ bằng bản không gắn
bộ đếm. Chỉ số này không dự đoán trực tiếp điểm U theo hạn.

## Chính sách đổi cặp

Bật `IU_D_ESCAPE=1` trước khi khởi động. Biến `IU_E_ESCAPE` được đọc một
lần trong tiến trình. Bỏ biến hoặc nhập khác hai giá trị sau sẽ giữ 4D.

* `gate` dùng đúng cặp gần nhất như 4D với 2–256 chi tiết. Phải có độ
  xuyên dương và bình phương độ xuyên của cặp đạt ít nhất 50% tải của
  chi tiết đã chọn, kể cả phần vượt tường. Giữ thứ tự hai hình theo chỉ
  số như khi tính tải.
* `large` giữ 4D đến 256 chi tiết. Với 257–640 chi tiết, chỉ xét vị trí
  mới có cả hai tâm trong khoảng giữa hai tâm cũ cộng trừ tổng hai nửa
  chiều dài. Mỗi vật cản được kiểm tra bằng điểm gần nhất trên khoảng này
  và nửa chiều dài lớn hơn của hai hình. Nếu còn hơn 96 vật cản có thể
  chạm, bỏ toàn bộ lần thử. Mỗi lần tối đa 12 ứng viên × 2 hình × 96
  phép định giá, ngoài hai lần duyệt danh sách ban đầu. Ngưỡng này giới
  hạn số phép tính chứ không đảm bảo thời gian tuyệt đối.

Hai nhánh chỉ đổi đề xuất tại `stall == 4` của style 14. Nghiệm vẫn phải
qua Energy và kiểm tra hợp lệ. Tắt `IU_D_ESCAPE` và khởi động lại để bỏ
toàn bộ bước đổi cặp. Chạy lại phép so sánh chất lượng ở cùng hạn để
đánh giá các chính sách mới.

## Cặp PGO dùng trong campaign

Cặp này biên dịch trực tiếp `kernel.cpp` gốc bằng GCC, không chèn đồng hồ,
hàm đọc RNG hay bộ đếm riêng. Từ gốc repo trên Linux, cần có `pairs4c/cpu`
đã qua kiểm tra 4C, GCC cùng phiên bản và lệnh `nm`. Nếu chưa có cặp CPU,
tạo bằng `python -m phase4c.build --modes cpu`. Giữ nguyên cặp CPU sau đó.

```sh
python -m unittest -v phase4e.cpu.test_pgo
python -m phase4e.pgo runs/d45s223/finish/223/finish
python -m phase4e.pgo --check runs/d45s223/finish/223/finish --output runs/pgo-check.json
```

1. Cả hai lượt biên dịch đều dùng cờ CPU của 4C, cùng trình biên dịch và
   cùng đường dẫn đầu ra. Lượt đầu thêm `-fprofile-generate`. Một tiến trình
   riêng chạy **228, IN51, Z80252** theo thứ tự này, một lần mỗi đơn ở
   seed 941, style 14, 24 vòng, `IU_D_ESCAPE=1`, dùng sơ đồ từ mốc 45 giây.
   Checker xác nhận đầu ra trước khi chấp nhận dữ liệu huấn luyện.
2. Sau khi tiến trình huấn luyện thoát và GCC ghi tệp `.gcda`, biên dịch
   lại với `-fprofile-use` và `-Werror=missing-profile`. Đối chiếu các hàm
   C xuất ra với CPU. Chép nguyên `libpopulation.so` từ cặp CPU.
3. `pairs4c/pgo/pair.json` ghi lệnh, cờ, compiler, SHA-256 của nguồn native,
   hai thư viện, bộ đếm và metadata. `training.json` lưu cấu hình, số liệu
   từng đơn, mã băm dữ liệu đầu vào, ảnh chụp, kết quả và mã huấn luyện.
   Giữ cả `counters/` và cặp `cpu` cùng thư mục cha. Hàm
   `phase4e.pgo.validate(Path("pairs4c/pgo"))` kiểm tra hiện trạng trước
   khi chạy. Dùng thư mục mới nếu cần biên dịch lại. Có thể đổi thư mục
   cha bằng `--pairs`. Quay về cặp `cpu` để tắt PGO.
4. `--check` dùng đúng hai tệp phát hành và đối chiếu SHA-256 của ba ảnh
   chụp đã huấn luyện. Dùng hai seed 223 và 317, style 14, 48 vòng, bật
   Escape 4D, một lượt nóng và ba lượt đo, ghim CPU theo đơn. Dùng
   `--escape off` để đo thêm khi tắt. Trong số liệu chi tiết, `scalar`
   là cặp CPU. Mọi lượt phải trả về tọa độ trùng từng byte, qua checker
   và cùng cả bốn bộ đếm của ABI công khai. Bản này không xuất RNG.
   Kết quả tách 6 cặp huấn luyện và 16 cặp thuộc 8 đơn còn lại, đồng
   thời báo đủ 22 cặp. Không tính hệ số tăng tốc cho nhóm bị lệch.

Tám đơn ngoài huấn luyện vẫn thuộc bộ 11 đơn dùng sàng lọc các phương án
trước đó. Kết quả của chúng chỉ đo khả năng áp dụng hồ sơ GCC sang đơn
khác trong cùng bộ. Muốn xác nhận ảnh hưởng đến chất lượng, phải so
sánh theo ngân sách thời gian của campaign.
