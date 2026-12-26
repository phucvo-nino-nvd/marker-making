# 4C · Mất bao lâu để đạt hiệu suất vải cao hơn?

**Ưu tiên thử CPU + Rust ở ngân sách 120 giây.** Trên 11 đơn chạy đồng thời, hai vCPU mỗi đơn, cấu hình này tăng U gộp ở cả ba seed và giảm trung bình 9,62 m vải cho cả bộ so với 4A. Ở 180 giây, cả hai cấu hình 4C thắng hai seed và thua seed 223. Chưa nên đổi mặc định. Chạy lại bằng [hướng dẫn 4C](README.md).

## Kết quả đủ bộ

U gộp của một lần chạy dùng phương án tốt nhất hợp lệ cho từng đơn. Bảng ghi trung bình số học của ba lần chạy theo seed 223, 317 và 727. Mỗi lần dùng một cấu hình cho cả bộ, kể cả dev3. Cột chênh lệch dùng điểm phần trăm. T86 và T87 là trung vị thời gian đạt ngưỡng, chỉ ghi khi đủ ba seed đạt. Thời gian tính từ khi khởi chạy từng tiến trình đến khi công bố kết quả, ghép theo thời gian tương đối. Các mốc trung gian lấy từ trace. Chỉ ba phương án cuối mỗi đơn được kiểm lại độc lập.

| Hạn mỗi đơn | Cấu hình | U gộp | Chênh lệch | Vải cả bộ (m) | T86 (s) | T87 (s) | Thắng 4A |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 120 s | 4A finish | 86,8805% | — | 7.019,14 | 26,58 | 0/3 đạt | — |
| 120 s | CPU + Rust | **87,0027%** | +0,1222 | 7.009,52 | 21,96 | 1/3 đạt | 3/3 |
| 120 s | ISA + Rust | 86,9790% | +0,0985 | 7.011,42 | 23,70 | 2/3 đạt | 2/3 |
| 180 s | 4A finish | 87,1828% | — | 6.994,91 | 22,27 | 139,60 | — |
| 180 s | CPU + Rust | 87,2137% | +0,0310 | 6.992,44 | 22,00 | **100,82** | 2/3 |
| 180 s | ISA + Rust | **87,2214%** | +0,0386 | 6.991,92 | 22,31 | 113,88 | 2/3 |

Nguồn số liệu gồm [chiến dịch 120 giây](evidence/combined120.json) và [chiến dịch 180 giây](evidence/combined180.json). Mỗi chiến dịch chạy lại từ đầu. Lịch tìm kiếm phụ thuộc ngân sách, vì vậy kết quả ở giây 120 của lượt 180 giây có thể khác kết quả cuối của lượt 120 giây.

### 87% có đến sớm hơn ở từng seed?

| Seed | T87 4A (s) | T87 CPU + Rust (s) | T87 ISA + Rust (s) | U cuối 4A | U cuối CPU + Rust | U cuối ISA + Rust |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 223 | **76,36** | 100,82 | 107,77 | **87,3696%** | 87,2051% | 87,2612% |
| 317 | 139,60 | 137,38 | **113,88** | 87,0860% | 87,1056% | **87,1364%** |
| 727 | 143,36 | **96,87** | 115,44 | 87,0927% | **87,3305%** | 87,2665% |

- Ở ngân sách 180 giây, so trung vị của hai nhóm cho thấy T87 của CPU + Rust giảm 38,78 giây, tức 27,8%. Trung vị của hai nhóm rơi vào hai seed khác nhau. Nếu tính tỉ số T87 theo từng cặp rồi lấy trung vị thì CPU + Rust đạt **1,016×**, ISA + Rust đạt **1,226×**. Với ba cặp, kết luận nhạy với cách tổng hợp.
- [Thời gian đạt đúng mức U cuối của 4A ở 180 giây](evidence/quality180.json) cho thấy cả hai bản mới chỉ đạt ở 2/3 seed. Riêng seed 223, CPU + Rust tốn thêm 13,22 m vải so với 4A. Ở seed 727, nó tiết kiệm 19,29 m. Chưa có bằng chứng về hệ số tăng tốc toàn quy trình ổn định 1,2–1,5×.
- ISA + Rust tăng số lần gọi tìm kiếm style 14 từ 9.628 lên 11.729 trung bình mỗi bộ ở 180 giây, tăng 21,8%. Số lần gọi không phản ánh trực tiếp số nghiệm khác nhau hay số mét tiết kiệm. Mức cải thiện U chỉ 0,0386 điểm phần trăm. Đây là lý do cần đo thêm chất lượng của các lần tìm kiếm mới trước khi mở rộng tối ưu tính toán.
- Không bản 4C nào đạt 87% trong 90 giây ở ba lượt 180 giây. U cao nhất cả hai chiến dịch là 87,3696% của 4A. Mốc 87,4% và 90% vẫn chưa đạt trong phạm vi này. Không suy rộng kết quả sang hạn 600 giây.

## Từ sàng lọc đến đủ 11 đơn

- [45 giây, bốn đơn](evidence/f45/audit.json), seed 223, gồm 9968, V3207-BLUE, 228 và IN51. Đối chứng đạt 84,1752%, CPU + Rust đạt 84,5918%, CPU bảng gọn đạt 84,3328% và CPU bảng gọn + Rust đạt 84,5380%. Đây là vòng sàng lọc có các phép đo khác trên các lõi tách biệt.
- [90 giây, 11 đơn](evidence/f90/audit.json), seed 223. Bản bảng gọn + Rust tăng U từ 86,6715% lên 86,9535%, giảm 23,13 m vải và rút T86 từ 26,53 xuống 20,74 giây. T85 tăng từ 8,65 lên 9,30 giây. Trong hai chiến dịch dài hơn, bản ISA dùng bảng gọn kèm cờ biên dịch theo CPU máy đích, khác cấu hình 90 giây.
- [120 giây](evidence/combined120.json), hiệu suất trung bình của CPU + Rust cao nhất ba cấu hình và tăng ở cả ba seed, với mức tăng từ 0,0097 đến 0,2016 điểm phần trăm. T86 tốt hơn ở 2/3 seed. Đối chứng không đạt 87% ở seed nào, CPU + Rust đạt ở 1/3 seed, ISA + Rust đạt ở 2/3. Mức U trung bình vượt 87% không đảm bảo mọi lần chạy đều đạt ngưỡng.
- [Đạt cùng mức U của đối chứng 120 giây](evidence/quality120.json). Kết quả theo seed nằm trong bảng dưới. Tỉ số trung vị 1,462× phụ thuộc việc chọn chính điểm cuối của đối chứng làm mục tiêu. Không dùng con số này làm hệ số tăng tốc chung.

| Seed | U cuối của 4A | Thời điểm 4A đạt (s) | CPU + Rust (s) | ISA + Rust (s) |
|---:|---:|---:|---:|---:|
| 223 | 86,8861% | 117,70 | 80,20 | Chưa đạt |
| 317 | 86,7779% | 117,86 | 80,61 | 85,28 |
| 727 | 86,9775% | 117,77 | 115,25 | 106,66 |

Các chiến dịch 120 và 180 giây dùng cùng 11 đơn và ba seed. Mỗi seed được ghim một máy và các cấu hình dùng cùng cặp CPU cho từng đơn. Thứ tự được đảo giữa các ngân sách. Đây là kiểm tra độ ổn định theo thời gian trên cùng bộ dữ liệu. Ba seed chưa đủ để bảo đảm kết quả trên đơn mới hay máy khác.


## Kết quả trên mỗi phần

Các hệ số trong bảng đo các phạm vi khác nhau. Không nhân chúng để dự đoán tốc độ toàn đơn.

| Phép đo cùng công việc | Kết quả | Phạm vi |
|---|---:|---|
| [Lọc dải ngang](evidence/screen/report.json) | 1,081× | 10 mẫu có nghiệm, 6 đơn, style 12 và 14 |
| [Cận hình chiếu](evidence/screen/report.json) | 1,048× | Cùng tập mẫu |
| [Ghép hai cách trên](evidence/screen/report.json) | 1,121× | Cùng tập mẫu. 12/12 trường hợp khớp, kể cả hai lần cùng không có nghiệm |
| [Ghép hai cách trên](evidence/deep/report.json) | 1,104× | Style 14, 11 đơn × 2 seed, 22/22 có nghiệm và khớp |
| [Thêm bảng gọn](evidence/fulldeep/report.json) | 1,149× | Cùng 22 trường hợp. Nhanh hơn 4A ở cả 22 |
| [Thêm cờ CPU theo máy](evidence/isa/report.json) | 1,163× | 11 đơn, seed 223. Bản bảng gọn cùng lượt đạt 1,124× |
| [Rust AVX so với Rust gốc](evidence/rt01.txt) | 2,257× | Chỉ biến đổi đỉnh và tính hộp bao |
| [C++ AVX qua FFI so với Rust gốc](evidence/rt01.txt) | 2,214× | Cùng kernel, gồm chi phí gọi từ Rust |
| [Rust AVX ở bước lượng giá](evidence/rt01.txt) | 1,122× | Hai bản sao một mảnh của đơn 228 |
| [Rust AVX trong worker](evidence/trajectory.txt) | 1,044× | 12 cặp chạy 24 chi tiết từ đơn 228, hai seed, cùng trạng thái và RNG |

**Chọn Rust AVX cho bước biến đổi đỉnh.** Thử nghiệm gồm 704 đa giác thật, 20.884 đỉnh, 17 hình kiểm biên và 30 phép biến đổi. C++ qua FFI tốn thêm khoảng 2% ở cùng tác vụ. Chưa có cơ sở chuyển cả solver sang C++. Ở các lượt đơn thật, cờ Rust được truyền vào tiến trình con. Số vòng Duet xác nhận có thử gọi Duet, không đếm trực tiếp từng phép AVX. Duet chỉ bắt đầu sau khoảng 18 giây nên đừng quy thay đổi T85 cho Rust.

### Thử nghiệm CUDA trên A100-SXM4-80GB

1. [Quét riêng từng hướng](evidence/gpu.jsonl) mất 289,65 ms so với CPU 223,49 ms trên năm marker có lượt quét. Một marker không có lượt để đo. Gom luôn cả trace đã biết trước mất 14,85 ms nhưng phá vỡ ràng buộc thời gian thực giữa các lần đặt. Không dùng con số này để dự báo tốc độ.
2. [Ghép hai hướng của cùng chi tiết](evidence/gpu2.jsonl) chỉ gửi một gói rồi chọn và tinh chỉnh theo thứ tự cũ. CPU mất 467,91 ms, GPU 159,49 ms, nhanh 2,934× ở riêng bước đặt chi tiết. Đã tính đóng gói, truyền, kernel, chờ và tinh chỉnh, chưa tính cấp phát ban đầu, chuẩn bị vật cản và phần tìm kiếm khác. Tất cả 11 marker khớp. Trên 228 và IN51, bộ đệm chỉ đủ đo đoạn đầu. Chín marker còn lại đạt 2,567×.
3. [Tích hợp vào toàn lượt tìm kiếm style 14](evidence/greplay.json) trên 11 marker seed 223 có 3.940 lần xử lý GPU thành công, 245 lần đi đường CPU, không lỗi. Khớp tọa độ, mã trả về và cả bốn bộ đếm. Thời gian cộng các trung vị sau làm nóng là 3,321 s ở 4A, 2,879 s ở CPU bảng gọn, 2,792 s với GPU. Tương ứng **1,190× so với 4A và 1,031× so với CPU bảng gọn**. [Bản bỏ đếm cặp thô](evidence/gfast.json) đạt 1,206× so với 4A, chỉ để đo thời gian. Đây không phải số đo của 11 đơn chạy chung một GPU.
4. Thử GPU trên **đơn thật 45 giây**, cả hai phía đều dùng CPU bảng gọn + Rust AVX. Mỗi đơn ghim hai vCPU, giữ khóa trên một A100, khởi chạy tiến trình mới, đảo thứ tự ở seed thứ hai. Tính cả khởi tạo CUDA và ghi thống kê, loại thời gian lấy khóa và kiểm lại. Các thử nghiệm dùng hai CPU còn lại khi các lượt CPU trên 11 đơn đang chạy. Trên mỗi máy, các nhóm vẫn dùng chung tài nguyên bộ nhớ.

| Đơn | Seed 223, CPU → GPU | Seed 317, CPU → GPU |
| --- | ---: | ---: |
| [IN51](evidence/cold/audit.json) | 86,9384% → 87,4135% | 86,0076% → 86,6454% |
| [228](evidence/cold228/audit.json) | 83,7801% → 84,2844% | 84,8459% → 84,3875% |
| [9968](evidence/cold9968/audit.json) | 83,3695% → 83,1051% | 82,8498% → 82,9021% |

IN51 được chọn vì replay có lợi nhất. Hai đơn khác giúp kiểm tra khả năng áp dụng rộng hơn, mỗi đơn chỉ thắng một seed. 12 lần chạy đều hợp lệ và đúng hạn. CUDA dùng cho style 14, còn Population và bộ điều phối vẫn trên CPU. Không cộng các chênh lệch trên vào kết quả 11 đơn, không tự động bật CUDA cho tất cả.

## Kiểm toán và khả năng tái lập

- Gốc 4A `a3248c9`, [hướng dẫn chạy](README.md). ThunderCompute, mỗi máy 24 vCPU và hai A100 80 GB. Phép đo CPU đủ bộ dùng 22 vCPU. Python 3.12.13, GCC 11.4.0, rustc 1.101.0, CUDA 12.8. Hai bản CPU dùng cùng binary Rust với cờ bật/tắt. Hai thư viện native của đối chứng biên dịch lại có SHA-256 trùng hai thư viện biên dịch từ nguồn 4A.
- **Đã loại hai lượt đầu.** Mình ghép `libcutting` thử nghiệm với `libpopulation` gốc trong s45 và p90. Bản PACK dừng bất thường khi chạy p90. Hai thư viện chia sẻ con trỏ tới `Tables` và `Profile` khác bố trí. Không có stack trace để xác định chính xác lệnh gây lỗi. [Nhật ký lỗi](evidence/p90.txt) và [lượt chạy lại](evidence/paired.txt). Các phép đo đơn thật báo cáo ở đây đều đã dùng đúng cặp. Replay riêng `iu_search` không nạp Population.
- Ở 45 và 90 giây đã kiểm cặp thử nghiệm theo metadata và đối chiếu thủ công mã băm thư viện gốc. Các chiến dịch 120 và 180 giây bắt buộc xác minh mọi cặp ngay trước khi chạy. Bộ dựng kiểm tra nguồn, cờ và mã băm hai tệp. Sai một tệp sẽ bị từ chối. [Kiểm thử hồi quy](evidence/regcase.txt) kiểm tra cả tình huống đổi nhầm thư viện và thay cờ biên dịch.
- [Kiểm thử Python và Rust](evidence/qa.txt) qua 145 ca Python và 14 ca Rust trên từng cấu hình gốc và bảng gọn kèm Rust AVX. Hai benchmark Rust được gọi riêng. [Kiểm thử C++](evidence/unit02.txt) đối chiếu năm cấu hình, gồm trường hợp chỉ số đoạn vượt 255. [Bản CUDA ghép cặp](evidence/gpair.json) qua kiểm tra liên kết và chia sẻ bảng trước khi chạy.
- [Lệnh xuất đơn 228](evidence/cli.txt) với ISA + Rust tạo ba lựa chọn trong 28,78 giây ở hạn 30 giây. [Kiểm tra độc lập](evidence/cli-verify.txt) xác nhận cả ba và tệp trả lời trùng phương án tốt nhất.
- Checker tham chiếu không dùng cache lấy từ `7619e3c`, SHA-256 `4936098440b0db58e2709e4e35c765210c68bd7df220e9548dd711a485b93a36`. Đối chiếu lượng vải, ba lựa chọn, dữ liệu đầu vào, thời gian công bố, thoát tiến trình, mã băm và gán CPU. Các gói rút gọn giữ kết quả, manifest, bảng từng đơn và báo cáo đối chiếu. Trace và snapshot đầy đủ lưu bên ngoài Git, đối chiếu bằng [danh mục SHA-256](evidence/archives.sha256).
- Hai chiến dịch chính có 198 lượt đơn. Tính thêm lượt 90 giây là 220 lượt đủ bộ. Thêm 16 lượt ở vòng sàng lọc và 12 lượt so CPU với GPU trên ba đơn được **248/248 lượt đúng hạn, 744/744 phương án cuối hợp lệ**. Lệnh xuất thử đơn 228 được tính riêng. Các lượt bị loại do ghép sai thư viện nằm ngoài các số trên.
- Ba máy ThunderCompute đã được thu hồi. Thời lượng từ lúc yêu cầu tới lúc xác nhận thu hồi lần lượt 2.234,4, 1.226,3 và 1.228,6 giây. Làm tròn lên từng phút thành 80 phút máy, tính bảo thủ 3,17 USD/giờ/máy gồm cả 24 vCPU và 100 GB đĩa, ước tính 4,23 USD cho 4C, dưới hạn 6 USD. Đây là ước tính theo thời gian cấp máy. Chi phí cuối cùng phụ thuộc hóa đơn nhà cung cấp.

Sáu manifest của hai chiến dịch 120 và 180 giây trùng cả 137 mục mã băm. Đối chiếu với mã trên máy bàn giao thấy 15 tệp khớp nguyên byte và 111 tệp khớp sau khi chuyển CRLF thành LF. 11 mục còn lại gồm binary Rust, ba cặp thư viện kèm metadata và bản sao checker. Hãy dựng lại chúng theo hướng dẫn trên Linux. Bộ kiểm tra mã băm chỉ bao phủ những tệp được liệt kê trong manifest.

## Dùng kết quả thế nào

Thử `--native cpu --rust-avx` trước nếu nhóm cần hiệu suất cao trong 120 giây. Nếu ưu tiên 180 giây, đo đối chứng cả `--native stock` và `--native isa --rust-avx` trên cùng máy và nhiều seed hơn. Tách các vòng chạy khỏi công việc khác. Giữ seed 223 để kiểm tra hồi quy. Chỉ cân nhắc đổi mặc định khi mức cải thiện thời gian đạt cùng U lặp lại qua các cặp, cả ba phương án đều hợp lệ và lượng vải không tăng đáng kể ở các trường hợp yếu nhất.
