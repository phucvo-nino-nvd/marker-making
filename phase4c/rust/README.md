# 4C · Biến đổi đa giác trong Sparrow

Mục tiêu là đo thời gian tiết kiệm được khi Sparrow thử một vị trí. Số đo 4B bao gồm cả tìm kiếm và xử lý va chạm trong bước di chuyển. Nó chưa cho biết tỷ trọng riêng của phép biến đổi đỉnh. Vì thế phép thử này đo cả hàm hình học và một lượt đánh giá vị trí với cùng đầu vào.

## Bật và tắt

- Đặt `IU_C_RUST=1` trước khi khởi động tiến trình dùng [SeparationEvaluator](../../solver/vendor/sparrow/src/eval/sep_evaluator.rs). Tất cả nơi tạo evaluator này trong cùng tiến trình dùng chung giá trị đọc lần đầu. Bỏ biến hoặc đặt `0` và khởi động lại để trở về đường cũ. Luồng `strip --polish` không dùng evaluator này.
- Trên x86-64 hỗ trợ AVX, [hàm Rust](../../solver/vendor/jagua-rs/src/geometry/primitives/vertex_avx.rs) xử lý bốn đỉnh mỗi nhóm, đồng thời cập nhật hộp bao. Dữ liệu giữ nguyên thứ tự `x,y` trong `Point` với bố trí `repr(C)`. Dùng đúng ma trận `f32` của Jagua, kể cả giá trị sin khác 0 ở góc π. Từng tọa độ tính theo thứ tự hai phép nhân rồi hai phép cộng, không dùng FMA.
- Với phần dư 1–3 đỉnh, máy thiếu AVX, đa giác dưới bốn đỉnh hoặc phép phản xạ, dùng công thức gốc. Khi một cực trị bằng 0, quét lại hộp bao theo thứ tự cũ để giữ dấu của số 0. Cập nhật tâm, các đường tròn phụ và chỉ số bao lồi vẫn dùng chung mã cũ. Không thay đổi kiểm tra nghiệm `f64`, quy tắc va chạm hoặc thứ tự lấy mẫu.
- [C++17](avx.cpp) chỉ dùng để đo. Chương trình giải không cần thư viện này.

## Cách đo lại

Chạy từ gốc kho trên Linux x86-64 hỗ trợ AVX. Dùng CPU còn trống trong danh sách được phép của máy. Ví dụ dưới đây chọn CPU 0. Giữ cấu hình mặc định của Cargo, tránh đặt `-C target-cpu=native` riêng cho Rust.

```bash
set -euo pipefail
unset RUSTFLAGS CARGO_ENCODED_RUSTFLAGS IU_C_RUST
cargo build --manifest-path solver/Cargo.toml --release --locked --bin strip
cargo test --manifest-path solver/Cargo.toml --release --locked --bin strip -- --test-threads=1
libdir=$(mktemp -d)
g++ -O3 -std=c++17 -mavx -ffp-contract=off -fPIC -shared phase4c/rust/avx.cpp -o "$libdir/avx.so"
IU_C_AVX_LIB="$libdir/avx.so" taskset -c 0 cargo test --manifest-path solver/Cargo.toml \
  --release --locked --bin strip phase4c_bench -- --ignored --nocapture --test-threads=1
```

[Kiểm thử](tests.rs) so sánh từng bit của đỉnh và hộp bao cho cả góc 0°, 180°, số 0 có dấu, phép tịnh tiến lệch một đơn vị biểu diễn `f32` và các độ dài từ 3 đến 19. Kiểm tra thêm thứ tự phản xạ, cực bên trong, chỉ số bao lồi và kết quả cùng giá trị mất mát khi hai hình chữ nhật gần tiếp xúc.

Benchmark bắt buộc qua so sánh bit với mã gốc trên toàn bộ trường `pieces[].vertices` của 11 đơn, cả Rust lẫn C++, trước khi in các dòng `4c_ns`. Đo sau một vòng làm nóng, xoay thứ tự bốn nhánh qua tám vòng. Đơn vị là ns/lần gọi, càng nhỏ càng tốt.

| Trường | Khối lượng công việc |
| --- | --- |
| `stock` | Dùng `Point::transform_from` rồi `SPolygon::generate_bounding_box` như bản gốc. |
| `rust` | Cùng đầu vào, gộp biến đổi và tính hộp bao bằng AVX trong Rust. |
| `cpp_ffi` | AVX tương đương trong C++17, gồm đóng gói ma trận, một lần gọi FFI mỗi đa giác và tạo `Rect` ở Rust. Không sao chép cả đa giác qua biên ngôn ngữ. |
| `empty_ffi` | Cùng cách truyền tham số qua FFI, hàm C++ rỗng và hộp bao giả. Dùng để ước lượng chi phí gọi, không trừ khỏi `cpp_ffi`. |
| `eval_stock`, `eval_rust` | Gọi đầy đủ `evaluate_sample`, gồm tạo ma trận và kiểm tra va chạm. Hai bản sao của chi tiết đầu tiên đơn 228 cách nhau 4 mm theo hộp bao. Cùng 48 mẫu gồm hai góc, tám vị trí và ba ngưỡng dừng, lặp 4.000 lần mỗi nhánh mỗi vòng. |

Các hàng hình học dùng mỗi chi tiết một lần cho từng góc 0° và 180° trong mỗi lượt, lặp 160 lượt. Ma trận có sẵn trước khi đo. Không nhân trọng số theo số lượng đặt hàng. Lấy trung vị các tỷ số thời gian theo từng cặp trong cùng vòng, giữ cả số đo thô. So `stock/rust` để ước lượng lợi ích của phép gộp và AVX, `rust/cpp_ffi` để đánh giá có đáng thêm phụ thuộc C++, và `eval_stock/eval_rust` để kiểm tra lợi ích còn lại khi tính cả va chạm.

Một bố cục hai chi tiết chưa đại diện cho phân bố va chạm khi chạy Duet. Không suy ra tỷ trọng chi phí trong solver từ tỷ số giữa hai nhóm hàng vì đầu vào khác nhau. Để đổi mặc định cần đo lại theo thời gian thực trên 11 đơn, cùng giới hạn CPU và kiểm tra nghiệm độc lập.

## Nhiều lượt di chuyển phụ thuộc nhau

Trên máy x86-64 có AVX, chạy riêng phép đo [worker](../../solver/vendor/sparrow/src/optimizer/worker.rs). Phép đo này không cần thư viện C++.

```bash
unset IU_C_WORKER_CHILD_SEED
taskset -c 0 cargo test --manifest-path solver/Cargo.toml --release --locked --bin strip \
  phase4c_worker_trajectory -- --ignored --nocapture --test-threads=1
```

Đầu vào là 24 chi tiết với bốn đường bao cỡ S của đơn 228, gồm BK, BK-DX, FRP, FRT. Mỗi loại có sáu bản sao. Đặt trên lưới 6 × 4 với bước 600 × 340 mm để tạo va chạm, cho phép xoay 0° hoặc 180°. Đây là bố cục thử có chủ đích. Không dùng nó để tính U.

Với mỗi seed 223 và 317, dùng một worker của Sparrow với RNG Xoshiro256++. Sau mỗi vòng, dừng khi tổng mất mát bằng 0, nếu còn va chạm thì cập nhật trọng số GLS rồi tiếp tục, tối đa 16 vòng. Bước tìm vị trí kế tiếp sử dụng trạng thái vừa cập nhật.

1. Lượt kiểm tra trong cùng tiến trình gọi `search_placement` và `move_item` của Sparrow. So sánh hai nhánh theo từng từ 32 bit, gồm vị trí và góc từng mẫu, ngưỡng cắt, kết quả, số lần đánh giá, vị trí được chọn và mất mát sau khi di chuyển. Sau từng vòng kiểm tra số bước, điều kiện dừng, thứ tự các chi tiết, vị trí, mất mát, trọng số của từng cặp và thành vải, cùng bốn đầu ra kế tiếp của bản sao RNG. Hai mã kiểm FNV-1a 64 bit trên dòng `4c_worker` dùng để đối chiếu nhật ký. Điều kiện đạt dựa trên so sánh toàn bộ dãy.
2. Lượt đo gọi trực tiếp `worker.move_items()` với `IU_C_RUST=0` hoặc `1` trong các tiến trình con riêng vì Sparrow đọc cờ một lần. Mỗi lượt phải khớp toàn bộ dữ liệu trạng thái sau từng vòng của lượt kiểm tra. Chạy một cặp làm nóng rồi sáu cặp cho mỗi seed, đảo thứ tự giữa các cặp. Dòng `4c_worker_ns` báo tổng nano giây của các lần gọi `move_items()` trong một quỹ đạo. Tính trung vị `stock/rust` theo từng cặp và báo riêng từng seed.

Đồng hồ đo từ lúc lấy danh sách chi tiết còn va chạm, xáo trộn, tìm vị trí, đến khi cập nhật va chạm sau các lần di chuyển. Khởi tạo tiến trình, đọc đơn, dựng worker, cập nhật trọng số GLS giữa hai vòng và ghi trạng thái nằm ngoài đồng hồ. Phép đo chưa bao gồm điều phối Rayon, khôi phục nghiệm tốt nhất, các giai đoạn khác của Sparrow hoặc Duet.
