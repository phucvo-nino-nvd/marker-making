# Kết quả tham chiếu của Cutting Plan trên CPU

**11/11 đơn, 85,657117% hiệu suất gộp, 7.119,950 m vải và 55 sơ đồ ở mốc 600 giây/đơn.** Toàn bộ 33 phương án ở mốc này qua checker gốc và kiểm tra độc lập. Đây là kết quả thử nội bộ trên dữ liệu công khai.

Lượt đo sử dụng bản nghiên cứu CPU riêng phát triển từ `a403ddf`. PR này chỉ đưa vào [số liệu tổng hợp và chi tiết 11 đơn](benchmarks/cutting-plan.json). Mã thử nghiệm CPU, JSON bố trí và ảnh không nằm trong PR. Chạy lại `solver.cutting` trên main có thể cho kết quả khác. Thử nghiệm GPU ở [AUDIT.md](AUDIT.md) ứng với bài toán khác.

## Mốc mới trên main

Để tối ưu tiếp, đo lại trên [6da3181](https://github.com/phucvo-nino-nvd/marker-making/commit/6da3181f620c9b80cc5d07c42151ed6b40b9e2ab) hoặc commit mới hơn. Bản này bổ sung B3/B2 và một đường CUDA tùy chọn cho Cutting Plan trong `solver/cutting/native/population/`. Số đo cố định của slots trong PR này không đo đường CUDA đó.

| Hồ sơ đã commit | Nguồn đầu vào | Đơn hợp lệ | U gộp |
|---|---|---:|---:|
| [B3](https://github.com/phucvo-nino-nvd/marker-making/blob/6da3181f620c9b80cc5d07c42151ed6b40b9e2ab/docs/results/orders/b3-600.json) | 600 giây/đơn | 11/11 | 87,627025% |
| [B2](https://github.com/phucvo-nino-nvd/marker-making/blob/6da3181f620c9b80cc5d07c42151ed6b40b9e2ab/docs/results/orders/b2-3600.json) | 3.600 giây/đơn | 11/11 | 87,608204% |
| [Ghép hai nguồn](https://github.com/phucvo-nino-nvd/marker-making/blob/6da3181f620c9b80cc5d07c42151ed6b40b9e2ab/docs/results/orders/summary.json) | Tổng ngân sách nguồn 4.200 giây/đơn, cộng bước ghép | 11/11 | 88,170844% |

Các số trên được đọc từ hồ sơ của nhóm, chưa chạy lại ở bước bàn giao. Dùng B3 làm mốc tham khảo cho hạn 600 giây. Không quy phần tăng cho GPU khi chưa có đối chứng CPU/GPU.

## Sáu mốc trong cùng phiên tìm kiếm CPU cũ

| Giây/đơn | Đơn đạt | Checker gốc | Kiểm chặt | U gộp | Tổng vải (m) | Sơ đồ A |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 11/11 | 33/33 | 29/33 | 83,921374% | 7.266,430 | 66 |
| 30 | 11/11 | 33/33 | 30/33 | 84,547998% | 7.212,919 | 63 |
| 60 | 11/11 | 33/33 | 30/33 | 84,960011% | 7.178,180 | 58 |
| 120 | 11/11 | 33/33 | 30/33 | 85,245512% | 7.154,336 | 54 |
| 300 | 11/11 | 33/33 | 33/33 | 85,495705% | 7.133,506 | 50 |
| 600 | 11/11 | 33/33 | 33/33 | 85,657117% | 7.119,950 | 55 |

- Dữ liệu gồm 11 file của [bộ đề công khai](https://github.com/miqua2308/dataset-FinalHackathon/tree/988dae4f34e2b957d261f9e8d6a05b55343dd400). Nếu tách `dev3-105-pcs`, 10 đơn còn lại đạt 85,5990% và 54 sơ đồ ở mốc cuối.
- Chạy trên CPU qua WSL, 5 đơn đồng thời, 2 luồng hình học mỗi đơn, seed 223. Xoay tự do 0° hoặc 180° từng chi tiết. Không nhập giới hạn lớp, số bộ hoặc chiều dài bàn. Giữ 3 phương án khác nhau theo phối cỡ và số lớp. Chỉ dùng A tốt nhất để tính điểm. Mỗi sơ đồ được tính một lần dù sử dụng nhiều lớp.
- Giới hạn 600 giây cho mỗi đơn bao gồm tìm kiếm, kiểm tra trong solver và xuất JSON, dành 3 giây dự phòng. Tệp cuối ghi muộn nhất sau 597,180 giây và phiên dài nhất kết thúc sau 597,373 giây. Đo khoảng thời gian lớn hơn giữa đồng hồ đơn điệu trong WSL và mốc ghi tệp trên Windows. Khởi động trình thông dịch, kiểm toán lại và vẽ ảnh làm riêng.
- U gộp bằng tổng diện tích chi tiết chia tổng diện tích vải. Tính diện tích vải từng đơn theo khổ nhân tổng chiều dài sơ đồ có trọng số số lớp. Kiểm tra độc lập cho phép sai số khớp đỉnh 0,01 mm, yêu cầu biên và giao nội thất chặt trên tọa độ đã xuất. Sai khác ở mốc ngắn liên quan tới điểm tiếp xúc của các mảnh trên `228` và `232161`.
- Chỉ có một lượt chạy cho mỗi cấu hình. Mốc 60 giây còn thiếu 0,040 điểm phần trăm so với 85%. Mốc 600 giây cao hơn bảng tham khảo của nhóm (85,443097%) khoảng 0,214 điểm phần trăm. Chưa đồng nhất môi trường và cách đo giữa hai bên. Từ giây 300 đến 600 tiết kiệm thêm 13,556 m.

## Những thay đổi đáng giữ để thử trên main mới

1. **Kiểm tra tiếp xúc.** Với các cặp giao rất nhỏ, thử dịch một đa giác đúng 1/128 mm theo trục trên bản sao để chứng minh có thể tách trong dung sai. Quay về phép kiểm gốc nếu không chứng minh được. Thời gian CPU của checker giảm khoảng 73% trên 11 phương án A đã lưu, bỏ qua đọc tệp và tìm kiếm. Một biến thể thử phối cỡ sớm có 4/33 phương án ở 60 giây bị checker gốc từ chối khi chấm lại nên đã loại. Luôn giữ checker gốc độc lập ở bước xác minh.
2. **Tìm cách xếp khác ở mép phải.** Thử tháo một nhóm mảnh ngoài cùng, chèn lại theo thứ tự khác rồi nén. Trước khi xuất, thử dịch nguyên mảnh tối đa 0,0005 mm mỗi trục để hạn chế sai số số thực ở điểm chạm. Kiểm tra lại trước khi nhận nghiệm.
3. **Phối cỡ theo phản hồi.** Đơn một cỡ ưu tiên các ước của nhu cầu. Với nhiều cỡ, thử thêm tổ hợp sau giai đoạn khai thác ban đầu. Dùng giá đối ngẫu của bài toán số lớp và số lớp có thể dùng để xếp hạng. Thử nhiều tổ hợp quá sớm làm giảm hiệu suất trong lần đo này.

Điểm cần nghiên cứu tiếp là `9968`. Bản cuối đạt 81,6372% ở 600 giây, thấp hơn lượt thí điểm CPU cũ đạt 83,6811% ở khoảng 568 giây. Kiểm tra các phương án ghép S/XL và M/L trên cùng điều kiện. Không thay riêng nghiệm cũ vào tổng của lượt mới.
