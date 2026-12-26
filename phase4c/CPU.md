# 4C · Giảm tính toán hình học trong Neighborhood

Mục tiêu là giảm thời gian chạy style 14 ở cùng lượng công việc với 4A
(`a3248c9`). Mọi thay đổi mặc định đều tắt. Khi so riêng thuật toán, giữ
nguyên trình biên dịch, kiến trúc và các cờ tối ưu của từng thư viện. Giữ
số thực double và thứ tự tính, không bật `-ffast-math`.

| Cờ thêm | Phạm vi |
| --- | --- |
| Không có | Đối chứng |
| `-DIU_C_SCAN` | Lọc vật cản theo dải ngang khi đặt và dời chi tiết |
| `-DIU_C_PROJ` | Bỏ chiếu lên phía đối diện khi khoảng cách có cận dưới đủ lớn |
| `-DIU_C_CPU` | Bật đồng thời SCAN và PROJ |
| `-DIU_C_CPU -DIU_C_PACK` | Thêm bảng chỉ số gọn vào bản SCAN + PROJ |

Các cờ tác động cả các style khác dùng chung hàm. Giữ nguyên seed, số bước,
quy tắc nhận nghiệm và kiểm tra hợp lệ.

## Cảnh báo ABI khi dùng hai thư viện

**Luôn biên dịch và nạp cùng cặp `libcutting.so` và `libpopulation.so`.**
Chữ ký các hàm C không đổi, nhưng Python chuyển thẳng con trỏ
[`Tables*`](../solver/cutting/native/kernel.cpp) từ `iu_create` sang
[`pop_create`](../solver/cutting/native/population/kernel.cpp). Cả hai thư viện
đều có thể tạo, đọc hoặc dùng lại cùng một `Profile` trong bộ nhớ đệm.
PROJ thêm hai trường `double`. PACK thay đổi vị trí nhiều trường, kích thước
và yêu cầu căn hàng. Trộn bản gốc với CPU cũng có thể đọc ngoài vùng nhớ
ngay cả khi tắt PACK. Trộn các cặp có thể làm hỏng kết quả hoặc dừng tiến trình.

Từ gốc repo trên máy Linux, dùng [build.py](build.py) để tạo từng cặp bằng
cùng trình biên dịch C++17 và cùng bộ macro. Lệnh đầu tạo ba thư mục mặc định.
Lệnh sau chỉ dùng nếu cần thử kiến trúc CPU riêng.

```sh
python -m phase4c.build
python -m phase4c.build --modes isa
```

| Thư mục trong `pairs4c/` | Cấu hình campaign | Macro dùng chung | Cờ riêng thêm cho `libcutting.so` |
| --- | --- | --- | --- |
| `stock` | `finish`, `rust` | Không có | Không có |
| `cpu` | `cpu`, `cpu+rust` | `IU_C_CPU` | Không có |
| `next` | `next`, `next+rust` | `IU_C_CPU`, `IU_C_PACK` | Không có |
| `isa` | `isa`, `isa+rust` | `IU_C_CPU`, `IU_C_PACK` | `-march=native -ffp-contract=off` |

Mọi cấu hình giữ `-march=native` cho `libpopulation.so`. Nếu so trực tiếp
`isa` với `next`, hai tệp `libpopulation.so` phải có cùng SHA-256. Nên
biên dịch trên máy chạy thử vì bộ lệnh đích phụ thuộc CPU. Cần kiểm tra
tính tương đương riêng cho `isa` dù đã tắt gộp phép nhân và cộng.

Lệnh build không ghi đè thư mục đã có. Nếu đã có `cpu` và `next` hợp lệ thì
chỉ cần thêm `python -m phase4c.build --modes stock` cho đối chứng.
[Campaign](campaign.py) kiểm tra tất cả các cặp trước khi tạo đầu ra và
bắt đầu tính giờ. Mỗi thư mục phải chứa hai tệp thư viện cùng `pair.json`
dưới dạng tệp thường. Kiểm tra gồm đường dẫn, lệnh biên dịch, macro, mã băm
của cả hai thư viện và danh sách chính xác kèm SHA-256 của `native/kernel.cpp`,
`native/*.hpp`, `native/population/*.hpp` và `native/population/*.cpp`.
Để quay về đối chứng, chọn `finish` với toàn bộ cặp `stock`.
Các kiểm tra này thuộc campaign. Nạp trực tiếp qua `CUTTING_LIB_DIR` bên ngoài
campaign không tự kiểm tra cặp.

## Lọc vật cản

[`Insertion::prepare`](../solver/cutting/native/place.hpp) đã tạo một dãy vật
cản cố định cho nhiều lần dò tọa độ y. Khi có ít nhất 24 vật cản, chia miền y
thành tám dải và giữ trong mỗi dải các vật cản có thể giao dải đó. Hai dải
ngoài cùng mở rộng ra vô cùng để cả phép dò ngoài tấm vải vẫn dùng đúng bộ lọc.
Các ngưỡng 24 và 8 là lựa chọn để thử, chưa được tối ưu trên dữ liệu.

Với `r = o.hh - EPS`, vật cản chỉ có hiệu lực khi `abs(y - o.y) < r`.
Phép trừ theo y đơn điệu. Nếu tại mép trên đã có `y - o.y <= -r`, có thể
bỏ vật cản ở toàn bộ dải bên dưới. Tương tự với `y - o.y >= r` ở mép dưới
cho phần bên trên. Khi dò vẫn xét lại điều kiện gốc ở y thực.

- Giữ nguyên thứ tự vật cản để giữ thứ tự cập nhật x và xử lý các khoảng chờ.
  Trong `place`, dãy đầu vào đã sắp theo mép trái nên loại bớt phần tử cũng
  giữ hiệu lực của điều kiện dừng sớm.
- [`Neighborhood::relocate`](../solver/cutting/native/improve.hpp) dùng cùng
  bộ lọc rồi sắp lại các khoảng như trước. `AdaptiveRepair` tự dựng dãy vật
  cản nên vẫn gọi `free_x` trên dãy đầy đủ.
- Mỗi vật cản có thể được chép vào tám dải. Nếu phần lớn chi tiết cao gần hết
  khổ vải hoặc có ít lần dò, chi phí lập và đọc dãy phụ có thể vượt phần tiết kiệm.

## Cận khoảng cách cho phép chiếu

[`Projection::inside`](../solver/cutting/native/relax.hpp) vẫn kiểm tra cả hai
phía của đường bao để xét va chạm. Sau khi xét hai đầu và phía thứ nhất, chỉ
xét tiếp phía đối diện nếu nó còn có thể cải thiện bình phương khoảng cách tốt
nhất. Mỗi [`Profile`](../solver/cutting/native/profile.hpp) lưu hai số bổ sung
tính một lần sau khi hoàn thành mọi đoạn.

Gọi `m` là hoành độ nhỏ nhất của tất cả đầu mút và `d` là giá trị nhỏ nhất
trong 0 và mọi `x1 - x0`. Trong hệ tọa độ của phía đang xét, với hệ số chiếu
`t` đã chặn vào [0, 1], ta có

    (x - x0) - (x1 - x0) * t <= (x - m) - d = u

Các phép trừ cùng thứ tự với mã gốc và phép nhân với hệ số trong [0, 1]
giữ cận này khi làm tròn. Điểm trên bậc ngang cũng có hoành độ ít nhất bằng
`m`. Khi `u < 0`, mọi bình phương khoảng cách ở phía này đều ít nhất bằng
`u*u`. Có thể bỏ cả phía nếu `u*u >= best`, vì mã gốc chỉ cập nhật khi nhỏ
hơn hẳn. Cận có thể lỏng với đường bao lõm sâu hoặc đoạn nghiêng dài.

## Bảng chỉ số gọn

`IU_C_PACK` đặt thông tin thường đọc của `Profile` vào hai khối 64 byte,
căn hàng 64 byte. Với libstdc++ x86-64 và `IU_C_CPU`, phần đối tượng chứa
bảng giảm từ 312 còn 128 byte. Con số này chưa tính vùng nhớ riêng chứa các
đoạn, bộ cấp phát hoặc phần đệm bên ngoài đối tượng. Chỉ số đoạn cuối lưu
một lần sau khi dựng đường bao.

Bảng giữ 64 ô như đối chứng. Chỉ số bắt đầu 0 đến 254 được lưu trực tiếp
trong một byte. Nếu ô chứa 255, khôi phục chỉ số đầy đủ bằng cách dò từ đoạn
255 với chính điều kiện dựng bảng `hi < cell/scale - half`, sau đó vẫn tra
với `hi <= y`. Điều này giữ nguyên kết quả kể cả khi số thực làm tròn y sang
ô kế bên. Nếu có nhiều đường bao rất dài, chi phí dò lại có thể lấn át lợi
ích của bảng gọn. Cờ cũ `IU_ENERGY_HINT` đọc trực tiếp bảng nên khi bật cùng
lúc, mã dùng bảng đầy đủ. Để đo riêng PACK, đối chứng là `IU_C_CPU`.

## Kiểm chứng

Từ thư mục gốc repo trên máy Linux có C++17, chạy
`python -m unittest phase4c.test_cpu`. [Bộ kiểm thử](test_cpu.py) biên dịch
năm chương trình trong thư mục tạm và so sánh đầu ra nhị phân từng trường hợp.

- Dò sát ranh giới dải, vị trí tiếp xúc và hai số double liền kề, với số vật
  cản lần lượt 23, 24, 97, 0 và 47. Đổi trục, đổi giới hạn dừng và so dãy
  vật cản có hiệu lực, x cùng bộ đếm.
- So kết quả trong và ngoài, khoảng cách và vectơ chiếu của các hình chữ nhật,
  có bậc lõm và cạnh nghiêng, cả hai trục, mọi kết hợp hướng quay và điểm sát biên.
- Dựng một đa giác có 512 cạnh liên tiếp với độ dốc khác nhau. Bắt buộc có ô
  với chỉ số bắt đầu lớn hơn 255. Tính lại chỉ số theo bảng đầy đủ, đối chiếu
  chỉ số và giá trị nội suy tại các ranh giới cùng hai số double lân cận.
- Ép chạy dời, xếp lại cụm, tính tải, tối ưu liên tục, rồi chạy riêng style 14
  với 12 vòng cho hai seed 223 và 317. Tắt hạn giờ, so nghiệm, loss, gradient,
  các bộ đếm và tám số tiếp theo của bộ sinh ngẫu nhiên tại các mốc.

Đây là kiểm thử hồi quy. Để đánh giá tốc độ, cần replay trên marker thật,
đối chiếu cả mã trả về, tọa độ, bốn bộ đếm và checker, rồi mới so thời gian
trên cùng lượng công việc. Trong lượt giới hạn thời gian, tốc độ có thể làm
thay đổi số vòng và nghiệm cuối. Cần đo riêng U và thời gian đạt ngưỡng.
