# SolarOpt Research Edition — START HERE

Bộ đặc tả dành cho coding agent, không chứa mã nguồn implementation, dataset, checkpoint hoặc benchmark đã chạy. Giải nén ZIP tại thư mục gốc clone `SolarOpt/`. ZIP có cấu trúc `docs/solaropt-research/`, giữ đúng tên. Không chép đè code hiện tại. Nếu đã có thư mục này, so sánh và lưu version riêng trước khi thay.

## File

- `SOLAROPT_RESEARCH_TECHNICAL_SPEC.md`: audit snapshot, architecture, contracts, CV, geospatial transforms, datasets, solver, physics, robust scenarios, incremental cache, experiments và gates.
- `SOLAROPT_RESEARCH_AGENT_MASTER_PROMPT.md`: prompt toàn ngữ cảnh, execution rules, quyền hạn, phối hợp agent và checkpoint.
- `SOLAROPT_RESEARCH_TASK_GRAPH.json`: 14 tasks, dependencies, gates, acceptance và blockers. Tất cả PENDING ban đầu, không phải trạng thái thực hiện.
- `README_START_HERE.md`: file này.

## Gửi agent

```
Đọc đầy đủ docs/solaropt-research/SOLAROPT_RESEARCH_AGENT_MASTER_PROMPT.md,
SOLAROPT_RESEARCH_TECHNICAL_SPEC.md, SOLAROPT_RESEARCH_TASK_GRAPH.json và README_START_HERE.md.
Đối chiếu workspace hiện tại, phản biện ngắn có bằng chứng, rồi thực thi T00–T07 theo dependency,
không dừng ở kế hoạch. Giữ bản lịch sử và không động POSEIDON. CPU-first, offline mặc định.
Chỉ đi P1/P2 khi gate và quyền/tài nguyên đủ; không push/merge/deploy hoặc tự tải dataset/model lớn.
Lưu actual test, paired benchmark, blockers và CV evidence. Không bịa thành tích.
```

G0 audit, G1 data/contracts, G2 CV + solver, G3 cache/repair + release local. P0 là mức tối thiểu ưu tiên. G4–G6 nghiên cứu nâng cao. Thời gian phụ thuộc máy và dữ liệu, không có bảo đảm hoàn thành overnight. Missing permissions/assets -> skip lane có căn cứ, không thay bằng giả lập và gọi kết quả thật. Các CLI trong spec là target cần triển khai, không phải lệnh đã tồn tại. Current repo commit được audit là `12736ed7b2841a72e935cac1aabf305f0838590e`. Nếu workspace tiến triển, giữ code mới, cập nhật audit.

Phạm vi: nghiên cứu hình học, CV, solver và screening năng lượng. Không phải thiết kế được chứng nhận, đánh giá tải mái, PCCC, điện hoặc lợi nhuận thực tế. Không công bố dữ liệu hoặc artifact của khách hàng/đội nếu chưa được phép. Không tự động phê duyệt thiết kế. Tất cả số benchmark mới phải do agent chạy thật và lưu manifest, không lấy target trong tài liệu làm kết quả.
