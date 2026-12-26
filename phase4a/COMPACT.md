# 4A · Nén theo đường găng

Một dải rộng 10 mm không lọt vào ba khe 9, 2 và 9 mm nếu các chi tiết khác đứng yên. Dịch đồng thời hai chi tiết chắn các khe có thể gom đủ chỗ. Ca kiểm thử dùng hai hàng như vậy để hạ chiều dài từ 60 xuống cận diện tích 50 mm.

Trong dữ liệu cỡ M có các dải dài cạnh mảnh lớn, chẳng hạn LOOP khoảng 685 × 36 mm trong 9968, LN 38 × 1.144 mm trong V3207-BLUE và WB 43 × 909 mm trong 228. Đây là động cơ khảo sát, chưa phải bằng chứng tăng điểm. Thuật toán không dùng tên đơn hàng hay mã rập.

## Cách tìm

1. Từ phương án đang dùng, chọn sơ đồ có nhiều phần dư so với cận diện tích và chiều dài chi tiết dài nhất, nhân số lớp. Giảm ưu tiên khi thử lại, tối đa ba lần cho cùng chiều dài.
2. Với hai chi tiết có hình chiếu lên trục y chồng nhau, lấy khoảng cách ngang cần thiết từ biên ngoài của miền cấm dịch chuyển (NFP). Mỗi cung đặt ràng buộc `x[j] ≥ x[i] + d[i,j]` cho tâm hộp bao. Tìm một thứ tự tô-pô phù hợp. Bỏ qua nếu có chu trình.
3. Ưu tiên đỉnh trên đường dài nhất. Tạm loại đỉnh đó khỏi phép tính khoảng cách từ hai mép vải, giữ thứ tự các đỉnh khác. Với mỗi y và góc hợp lệ, quét cực đại từ trái và phải để tính đường dài nhất qua đỉnh ở từng vị trí trong thứ tự. Các đường tránh đỉnh giữ nguyên, nên có thể rút ngắn từng đường găng khi nhiều đường cùng dài. Chi phí cho một đỉnh là O(n² + kn) với k cặp y và góc, sau khi có sẵn các biên NFP.
4. Đặt cả cụm ở trung điểm hai phương án dồn trái và dồn phải. Khi kẹt, cho phép một bước dịch có giới hạn trên bản thử. Tinh chỉnh bằng `polish` có sẵn. Chỉ nhận kết quả ngắn hơn qua `Search::feasible` rồi `Planner.update` với checker độc lập ở 0,01 mm.

Khác biệt với `compress_axis` là tìm lại cả thứ tự và vị trí ngang của các chi tiết liên quan tại mỗi y. Bộ LP trong `strip` thay đổi các phép tịnh tiến với các mặt phân cách đã chọn cho từng lần giải. Ở đây một bước có thể đổi phía của nhiều cặp.

## Giới hạn và đo lường

Một worker CPU, tối đa 256 chi tiết, bỏ qua khóa vị trí. Giữ nguyên chiều cả bộ ở chế độ `set`. Chỉ lấy mẫu y và dùng biên ngoài bảo thủ nên có thể bỏ sót hốc lõm hoặc cách xếp tốt. Thời gian kiểm tra và công bố được ước lượng, có thể vượt dự kiến. `compact4_layer_mm` đo mức giảm trên sơ đồ đã kiểm tra nhân số lớp cũ. `extra_compact_mm` đo mức giảm thực tế của phương án tốt nhất trong lần gọi. Cần so cùng seed và thời hạn với `overlap` để biết tác động lên điểm cuối.

Sau khi build thư viện 4A, dùng `python -m unittest phase4a.test_compact` để kiểm tra.

## Nguồn gốc ý tưởng

- [Murata và cộng sự (1996), mục III.B](https://users.ece.utexas.edu/~dpan/EE382V_PDA/papers/sp.pdf#page=3) dùng đường dài nhất trên đồ thị thứ tự để nén hình chữ nhật. Ở đây trọng số nằm trên cung và thay đổi theo biên đa giác cùng độ lệch y.
- [Gomes và Oliveira (2006), mục 2](https://paginas.fe.up.pt/~balobo/PPExt/Papers/GO06.pdf) mô tả nén và tách bằng ràng buộc NFP kết hợp tìm kiếm lân cận. Phép quét các vị trí trong một thứ tự ở trên là cách triển khai riêng của nhánh này.
