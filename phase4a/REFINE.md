# Đo lại sơ đồ có thể giúp cả cặp vượt phương án hiện tại

Trong lượt sàng lọc R1 trên ba đơn, mỗi đơn 60 giây, Joint tăng 0,340765 điểm phần trăm U gộp theo báo cáo của nhóm chạy thử. Chỉ có bốn cặp đo đủ chiều dài và chưa cặp nào rẻ hơn phương án lúc vào. Hai cách giải thích còn mở là một cột riêng lẻ đã giúp phương án khác hoặc diễn biến tìm kiếm thay đổi do thời gian. Số điểm trên chưa chứng minh hiệu quả của việc mở cặp.

## Thay đổi có kiểm soát

[JointRefine](../solver/cutting/joint_refine.py) kế thừa [Joint](JOINT.md), giữ cách liệt kê nghiệm nguyên, dự báo chiều dài, đường chọn cặp có lợi và các bước kiểm tra. Hai thay đổi được thử chung nên một lượt so sánh chưa thể tách riêng tác dụng của từng thay đổi.

1. **Mở sớm cặp gần hòa vốn.** Trong hai lượt mở cặp đầu tiên, nếu Joint không chọn được cặp, cho phép dự báo vượt chiều dài tốt nhất tối đa 1,5%. Chỉ kiểm tra nhánh này hai lần, khi còn ít nhất ba giây. Vẫn phải tìm được một vế có khả năng bù mức thiếu. Một cặp có thể cần dựng một hoặc hai sơ đồ mới.
2. **Đo lại đúng một vế.** Khi đã biết chiều dài thật, xét các sơ đồ mới của cặp chưa có trong phương án đang dùng. Chọn vế có tiềm năng lớn nhất tính theo số lớp. Cho phép thêm tối đa hai lượt trên cùng vế. Trong [Portfolio.batch](../solver/cutting/explore.py), lượt đầu dùng mode 0 và 1, lượt tiếp theo dùng 2 và 3. Đến `attempt == 2` mới có tìm kiếm từ bố cục sẵn có bằng mode 11 kết hợp nhánh quần thể nếu đủ điều kiện. Giữ nguyên bộ đếm lượt của planner và hai worker dùng chung.

Gọi `R` là chiều dài tốt nhất đã được chấp nhận, `C` là chiều dài cả phương án đang xét. Với sơ đồ dài `L`, chiều dài lý tưởng theo diện tích `I` và số lớp `h`, ước tính số mm có thể thu hồi bằng `h × min(0,04 × L, 0,25 × max(0, L − I))`. Chỉ tiếp tục nếu số này lớn hơn `C − R + 0,0005 × R`. Chẳng hạn, với `R = 500.000` mm, cặp đang dài hơn 2.000 mm phải có một vế có triển vọng tiết kiệm trên 2.250 mm. Các tỷ lệ này là giả thuyết phân bổ thời gian. Diện tích chỉ cho cận dưới về chiều dài.

Trước mỗi lượt đo lại, tính lại mức thiếu theo phương án tốt nhất mới nhất. Dừng khi cặp đã thắng hoặc vào warm, vế được chọn đã vào warm, không đủ tiềm năng, đã thử sơ đồ ba lần, có lệnh dừng, còn dưới hai giây hoặc thời gian đo lại tích lũy đạt 5% ngân sách hay ba giây, tùy mức nào nhỏ hơn. Giới hạn này được kiểm tra trước khi bắt đầu mỗi lượt, nên lượt cuối có thể vượt mức. Planner vẫn chịu trách nhiệm về hạn cuối.

## Đọc kết quả

| Bộ đếm | Ý nghĩa |
|---|---|
| `joint_near`, `joint_refine_calls` | Số cặp mở nhờ nới ngưỡng và số lần chọn lại một vế. |
| `joint_price_s`, `joint_geometry_s`, `joint_refine_s` | Thời gian chọn cặp, dựng ban đầu và đo lại. Ba khoản tách riêng, không gồm lần giải nguyên sau callback. |
| `joint_refine_marker_mm` | Chiều dài giảm trên một vế nhân số lớp dự kiến. Có thể dương trong khi phương án tốt nhất giữ nguyên. |
| `joint_incumbent_hits`, `joint_incumbent_mm` | Số lần và tổng mm cải thiện thực trên `accepted[0]` từ ngay trước lần dựng tới cuối callback của lượt đó. Có thể đến từ một tổ hợp khác dùng cột mới. |
| `joint_refine_incumbent_mm` | Phần trong `joint_incumbent_mm` đến từ lượt đo lại. Không cộng lần nữa. |
| `joint_warm_plans`, `joint_warm_columns` | Số phương án nguyên đã mở và số cột mới lần đầu quan sát trong warm. Nếu lần giải nguyên sau callback thay đổi warm, chỉ ghi nhận ở lần quan sát kế tiếp. Có thể bỏ sót thay đổi cuối cùng khi hết giờ. |

So với Joint và overlap trên cùng đơn, seed, phân bổ CPU và thời gian. Kiểm ba phương án bằng checker độc lập, so U gộp cả ở hạn ngoài và mốc tìm kiếm chung. Khi phần giảm chỉ xuất hiện ở chiều dài một vế, chưa thể quy thành lợi ích cho đơn. Nếu điểm tăng nhưng không có cột nào được quan sát trong warm hoặc không ổn định khi đổi cặp CPU, cần giữ giả thuyết về dao động thời gian.

[Lexicographic column generation with a tree search pricing algorithm](https://link.springer.com/article/10.1007/s00186-025-00905-3) nghiên cứu cách chọn nhiều cột theo ngưỡng chi phí giảm trong bài toán master hạn chế. Nhánh này dùng mức thiếu của cả phương án nguyên tính bằng mm. Ngưỡng mở cặp và quy tắc đo lại do nhóm đề xuất cho 4A.

Kiểm thử chính sách với `python -B -m unittest phase4a.test_joint_refine`. Các trường hợp dùng dữ kiện nhân tạo để phân biệt giảm tại một vế, giảm thực trên cả đơn, thay đổi do bước giải nguyên xen giữa và dừng sớm.
