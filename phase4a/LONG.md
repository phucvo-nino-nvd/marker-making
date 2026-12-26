# R5 · Chi thêm thời gian cho ba đơn khó

[Trở về kết quả 180 giây](RESULTS.md) · [Bảng tổng hợp](evidence/study.json) · [Seed 223](evidence/hard223/audit.json) · [Seed 317](evidence/hard317/audit.json) · [Seed 727](evidence/hard727/audit.json)

**Chưa có lý do đổi cấu hình mặc định cho 600 giây.** Với 9968, V3207-BLUE và 228, Refine nhỉnh hơn CPU-05 0,0325 điểm trên trung bình ba seed, nhưng thua 0,2732 điểm ở seed 223. Finish giảm 0,2068 điểm. Đừng suy ra thành tích 600 giây trên toàn bộ 11 đơn từ ba đơn này.

Mỗi máy chạy 3 đơn × 4 chế độ × 2 vCPU, dùng cùng bản build của vòng thử Pulse. Ba máy dùng seed riêng như trước. Thời hạn 600 giây gồm khởi động. Cả 36 tiến trình đều thoát trong hạn, 108/108 phương án qua checker gốc. Mốc muộn nhất 599,82 giây.

| Chế độ | U ở 180 s | 300 s | 450 s | 600 s | Giảm diện tích từ 180 tới 600 s |
|---|---:|---:|---:|---:|---:|
| CPU-05 | 84,2730% | 84,4194% | 84,6337% | 84,7442% | 17,87 m² |
| Finish | 83,9928% | 84,2422% | 84,4267% | 84,5373% | 20,79 m² |
| Pulse | 84,2445% | 84,4987% | 84,6373% | 84,6896% | 16,90 m² |
| Refine | 84,2646% | 84,3966% | 84,6420% | **84,7766%** | 19,43 m² |

Mỗi dòng là cùng một lượt chạy từ đầu đến 600 giây. Finish dùng phép nén cuối gần giây 597, vì vậy cột 180 không đo một lượt Finish có ngân sách 180 giây. Mốc trung gian dựa trên trace, chỉ bản cuối được chấm độc lập. Mức giảm diện tích 17–21 m² trên ba đơn gợi ý việc chỉ tăng thời gian khó bù được hơn 319 m² còn thiếu trên đủ bộ. Đây là so sánh quy mô, không phải một kết quả ghép.

## Chạy lại

Sau khi thiết lập môi trường và biến `i`, `s` trong [hướng dẫn](README.md), chạy trên mỗi máy.

```bash
cores=()
for ((j=0; j<24; j++)); do cores+=( "$(((j+2*((i+2)%3))%24))" ); done
run="runs/hard$s"
python -B -m phase4a.campaign "$run" --seconds 600 --seeds "$s" \
  --arms overlap finish pulse refine --orders 9968 V3207-BLUE 228 --cores "${cores[@]}"
python -B -m phase4a.audit "$run" --jobs 8
python -B -m phase4a.diagnose "$run"
```

Sau khi tập hợp chín thư mục của ba vòng 180, 180 và 600 giây, có thể kiểm lại phép gộp từ bằng chứng đã lưu.

```bash
python -B -m phase4a.study phase4a/evidence --hard
```
