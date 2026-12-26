# So sánh C, C++ và Rust khi lọc cặp hộp bao

```sh
python -m phase4e.lang.replay runs/d45s223/finish/223/finish --out runs/lang4e
```

Lệnh chạy trên Linux x86-64, cần GCC, G++ và rustc. Chương trình ghim
một CPU theo `--cpu` hoặc CPU đầu tiên được phép dùng. Thư mục đầu ra phải
mới. Xem lệnh biên dịch, phiên bản, mã băm, tọa độ đã băm và thời gian từng
lượt trong `report.json`.

Đầu vào là tọa độ ban đầu của sơ đồ có chiều dài nhân số lớp lớn nhất
trên từng đơn, theo cùng bộ nạp 45 giây của [replay CPU](../cpu/README.md).
Mỗi phần tử gồm tâm, hai nửa kích thước và mã hình, chiếm 40 byte như
`Placed`. Các hàm phải loại tiếp xúc đúng biên và xuất cùng dãy chỉ số
`(i,j)` với `j < i` như vòng lặp `Neighborhood::load`. So từng byte với
Python, kể cả một trường hợp tổng hợp cách biên một bước số thực.
Harness C gọi tất cả các phiên bản qua cùng một con trỏ hàm. Mỗi lần
phải khớp số cặp, cuối từng lô đối chiếu toàn bộ dãy.

* C11 và C++17 cùng mã nguồn để tách ảnh hưởng của trình biên dịch khi
  giữ nguyên thuật toán. Rust dùng cấu trúc `repr(C)` và cùng ABI.
* Nhánh scalar dùng tập lệnh x86-64 cơ sở và cho phép trình biên dịch
  tự vector hóa. Nhánh AVX2 xét bốn khoảng theo x rồi kiểm tra lại
  từng ứng viên theo đúng thứ tự. Bước chép tâm và nửa chiều dài vào
  hai mảng diễn ra trong khoảng đo. Bộ nhớ được cấp trước cho mọi bản.
  Không tính thời gian tạo đầu vào và đối chiếu từ Python.
* Làm nóng một lượt, đảo thứ tự, mặc định bảy lượt có ít nhất hai triệu
  cặp đầu vào mỗi lô. `ns_11` cộng trung vị thời gian một lượt của cả
  11 sơ đồ. Hai tỷ số chia thời gian C++ cơ sở hoặc C++ cùng tập lệnh
  cho thời gian của cấu hình. Lớn hơn một nghĩa là nhanh hơn.

Phép đo chỉ bao gồm lọc hộp bao và ghi danh sách cặp. Solver thật còn
chiếu biên hình học và cộng tải, không cần ghi danh sách trung gian,
và thường xét cả trạng thái chồng lấn sau khi di chuyển. Cần đo riêng
toàn bộ solver trước khi đổi ngôn ngữ hoặc bật tối ưu.
