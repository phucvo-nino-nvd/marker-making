# 4E · Lưu sơ đồ phụ và chọn phép tìm kiếm

Hai cờ chỉ bật trong phiên `search4=finish`. Gỡ cả hai để trở về luồng cũ.
Giữ nguyên số luồng, thời lượng từng lượt, tỷ lệ gọi population, cách chọn
mix, phần cuối Duo và quy trình kiểm tra. Các lượt mới chỉ thay đầu vào hoặc
kiểu tìm kiếm ở một số lượt đã có. Mốc so sánh là cùng build, cấu hình
CPU/GPU, số đơn chạy đồng thời, seed và ngân sách, chỉ đổi cờ đang đo.

## Sơ đồ phụ

Đối chứng `scratch` giữ một sơ đồ từ population hoặc từ lần dùng lại trước.
`IU_E_ARCHIVE=1`, `3`, `5` hoặc `8` thay bằng tối đa K sơ đồ phụ ở mỗi mix.
K=1 giúp tách tác dụng của cách thu thập mới khỏi tác dụng của tăng K.
Kho lưu tối đa tám mix gần đây, mỗi mix tối đa 768 chi tiết.

- Sau khi Focus bắt đầu chọn, chỉ xét mix đang trong phương án tốt nhất,
  đã đủ ba phương án, từ lượt số 2 tính từ 0 và còn trên 0,35 giây.
  Không thu thêm khi đã dừng hoặc còn tối đa 0,30 giây.
- Có thể giữ đề xuất từ hai phía CPU, population, hoặc sơ đồ vừa bị thay.
  Chiều dài lớn hơn sơ đồ đang giữ và kém dưới 6,5%, trong giới hạn chiều dài.
  Mỗi chi tiết được mô tả bằng loại hình, góc và ô vuông cạnh bằng 1/8 khổ
  vải tại góc trái dưới của hộp bao. Đếm đủ các bản sao. Nếu tỷ lệ trùng từ
  90% thì bỏ sơ đồ giống sơ đồ chính hoặc giữ bản ngắn hơn của hai sơ đồ phụ.
  Khi đầy, ưu tiên giữ các sơ đồ ngắn. Đây là chỉ số gần đúng về bố trí.
- Khi chững ít nhất ba lượt, đúng lượt CPU thứ hai mà đối chứng có thể dùng
  scratch, lấy sơ đồ có `length / best + 0.006 * age` nhỏ nhất làm điểm xuất
  phát cho style 14. Lấy ra trước khi chạy, chỉ giữ lại kết quả nếu còn đạt
  điều kiện và chưa thử đủ năm lượt liên tiếp. Không đưa trực tiếp sơ đồ
  lưu trong kho vào đơn. Chỉ Planner.update mới được thay cột đã kiểm tra.

Đọc các trường có tiền tố `e_archive_` trong stats. `retained` tính cả lần
giữ lại và thay thế, `peak` là mức đầy cao nhất của một mix. `from_*` ghi
nguồn đề xuất. `overlap_sum / compared` là tỷ lệ trùng trung bình với bản
gần nhất lúc xét. `reused` đếm lần lấy ra, `nonbest` đếm lần lấy bản dài hơn
bản ngắn nhất trong kho. `productive` chỉ tính khi lượt đó thật sự thay cột.
`layer_mm` tính từ chiều dài ngay trước khi xét kết quả của CPU thứ hai,
tránh tính lại phần CPU thứ nhất đã giảm.

## Lựa chọn thích ứng

`IU_E_ADAPT=1` chọn giữa kiểu 14 có phép gán lại và kiểu 12 dùng đổi cặp
trong cùng lượt. Chỉ áp dụng cho CPU thứ nhất ở Focus và các lượt native
trong Duet có giới hạn thời gian. Mỗi bên có một cửa sổ 16 lượt riêng,
gộp các mix đang hoạt động. Xếp theo tổng mm đã giảm qua kiểm tra nhân số
lớp lúc vào lượt, chia cho tổng thời gian thực thi native. Mẫu số dùng
tối thiểu 1 ms mỗi lượt. Giữ lựa chọn gốc khi thiếu dữ liệu hoặc chưa có
cải thiện, buộc thử kiểu còn lại sau bảy lần liên tiếp cùng kiểu. Nếu
Sparrow thắng trong cùng đợt xét, native không được ghi công. Cờ này không
đổi trọng số chọn mix của Region hay khoảng chuyển giữa Focus và Duet.

`e_adapt_calls`, `changed`, `ranked`, `probes`, `productive` và `layer_mm`
đều có tiền tố `e_adapt_`. Tách riêng theo
`e_adapt_{focus|duet}_{12|14}_{calls|s|layer_mm}` cho các lượt đã xét.
Lượt Duet cuối bị ngắt trước khi xét có thể chỉ xuất hiện ở tổng số lần chọn.

## Kiểm tra

Chạy từ gốc repo trên máy đo.

```bash
python -m unittest phase4e.search.test_search phase3a.test_pair phase3b.test_duet phase4d.test_region
```

Các bộ đếm mm theo lớp chỉ mô tả thay đổi cục bộ. Phương án sau giải lại
có thể dùng số lớp khác hoặc bỏ hẳn cột. Dùng U gộp, mức giảm vải cả đơn,
thời điểm đạt ngưỡng, ba phương án hợp lệ và thời gian thoát để quyết định.
