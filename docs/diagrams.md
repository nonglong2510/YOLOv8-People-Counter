# Bộ sơ đồ hệ thống

Các sơ đồ dưới đây mô tả phiên bản hiện tại của ứng dụng: giám sát người qua webcam bằng YOLOv8, theo dõi sức chứa, lưu phiên theo lịch và quản lý thành viên tự nguyện với lượt ghé/ưu đãi. Có thể sao chép từng khối Mermaid vào Mermaid Live Editor.

## 1. Sơ đồ phân cấp chức năng

```mermaid
mindmap
  root((Ứng dụng giám sát và đếm người))
    Khởi tạo ứng dụng
      Đọc cấu hình JSON
      Nạp mô hình YOLOv8
      Kết nối webcam
    Giám sát trực tiếp
      Nhận diện người theo khung hình
      Hiển thị bounding box và số người
      Hiển thị FPS
      Tạm dừng và tiếp tục nhận diện
    Theo dõi sức chứa
      Làm mượt số người bằng trung vị
      Phân loại trạng thái sức chứa
      Hiển thị cảnh báo
    Quản lý phiên
      Bắt đầu và kết thúc thủ công
      Tự động bắt đầu và kết thúc theo lịch
      Ghi mẫu số người mỗi giây
      Tính thống kê phiên
    Quản lý lịch tuần
      Tạo và chỉnh sửa lịch
      Chọn các ngày trong tuần
      Bật hoặc tắt lịch
      Xóa lịch chưa có lịch sử phiên
    Báo cáo
      Xem năm phiên gần nhất
      Xuất báo cáo CSV
    Khách hàng và ưu đãi
      Tạo thành viên theo mã tự nguyện
      Ghi nhận lượt ghé thủ công
      Ưu đãi lượt đầu và mỗi lượt thứ năm
      Xem lịch sử, sửa tên, xóa hồ sơ
    Cấu hình
      Chọn webcam
      Điều chỉnh confidence và image size
      Điều chỉnh sức chứa tối đa
      Lưu hoặc khôi phục mặc định
```

## 2. Sơ đồ Use Case tổng quát

```mermaid
flowchart LR
  user([Người dùng])
  clock([Đồng hồ hệ thống])

  subgraph app["Ứng dụng giám sát người"]
    UC1((Xem video và số người trực tiếp))
    UC2((Tạm dừng hoặc tiếp tục nhận diện))
    UC3((Theo dõi trạng thái sức chứa))
    UC4((Quản lý phiên thủ công))
    UC5((Quản lý lịch giám sát tuần))
    UC6((Tự động bắt đầu hoặc kết thúc phiên))
    UC7((Xem lịch sử phiên))
    UC8((Xuất báo cáo CSV))
    UC9((Điều chỉnh và lưu cấu hình))
    UC10((Quản lý thành viên))
    UC11((Ghi nhận lượt ghé và ưu đãi))
    UC12((Xóa hồ sơ và lịch sử lượt ghé))
  end

  user --> UC1
  user --> UC2
  user --> UC3
  user --> UC4
  user --> UC5
  user --> UC7
  user --> UC8
  user --> UC9
  user --> UC10
  user --> UC11
  user --> UC12
  clock --> UC6
  UC5 --> UC6
  UC4 --> UC7
  UC6 --> UC7
  UC7 --> UC8
  UC10 --> UC11
```

## 3. Sơ đồ quan hệ dữ liệu

```mermaid
flowchart TD
  S["monitoring_schedules<br/>Lịch giám sát"]
  D["schedule_weekdays<br/>Các thứ áp dụng"]
  M["monitoring_sessions<br/>Phiên giám sát"]
  O["occupancy_samples<br/>Mẫu số người"]
  C["loyalty_members<br/>Thành viên tự nguyện"]
  V["loyalty_visits<br/>Lượt ghé và ưu đãi"]

  S -->|"1 - nhiều"| D
  S -.->|"0 hoặc 1 lịch cho mỗi phiên;<br/>một lịch có thể có nhiều phiên"| M
  M -->|"1 - nhiều"| O
  C -->|"1 - nhiều"| V
```

## 4. ERD / lược đồ cơ sở dữ liệu

```mermaid
erDiagram
  MONITORING_SCHEDULES {
    INTEGER id PK
    TEXT name
    TEXT start_time
    TEXT end_time
    INTEGER enabled
  }

  SCHEDULE_WEEKDAYS {
    INTEGER schedule_id PK, FK
    INTEGER weekday PK
  }

  MONITORING_SESSIONS {
    INTEGER id PK
    TEXT started_at
    TEXT ended_at "nullable"
    INTEGER capacity_limit
    INTEGER camera_index
    INTEGER schedule_id FK "nullable"
    TEXT demo_batch_id "nullable"
    INTEGER entry_count
    INTEGER exit_count
  }

  OCCUPANCY_SAMPLES {
    INTEGER id PK
    INTEGER session_id FK
    TEXT sampled_at
    INTEGER people_count
    INTEGER capacity_limit
    INTEGER camera_index
    TEXT status
  }

  LOYALTY_MEMBERS {
    INTEGER id PK
    TEXT member_code UK
    TEXT display_name "nullable"
    TEXT consented_at
    TEXT created_at
  }

  LOYALTY_VISITS {
    INTEGER id PK
    INTEGER member_id FK
    INTEGER visit_number
    TEXT visited_at
    TEXT offer_type "nullable"
  }

  MONITORING_SCHEDULES ||--|{ SCHEDULE_WEEKDAYS : "applies on"
  MONITORING_SCHEDULES o|--o{ MONITORING_SESSIONS : "may start"
  MONITORING_SESSIONS ||--o{ OCCUPANCY_SAMPLES : "contains"
  LOYALTY_MEMBERS ||--o{ LOYALTY_VISITS : "records"
```

`SCHEDULE_WEEKDAYS` có khóa chính ghép `(schedule_id, weekday)`; `weekday` dùng số từ `0` (thứ Hai) đến `6` (Chủ Nhật). `ended_at` và `schedule_id` trong phiên có thể rỗng. Phiên thủ công không gắn lịch; phiên tự động tham chiếu lịch đã kích hoạt. Thống kê phiên được tính từ các mẫu, không lưu thành bảng riêng.

`LOYALTY_MEMBERS.member_code` là duy nhất; tên hiển thị có thể để trống. Thành viên chỉ được tạo khi có đồng ý lưu mã. Xóa thành viên xóa theo `ON DELETE CASCADE` toàn bộ lượt ghé và lịch sử ưu đãi. Các lượt ghé được ghi thủ công, không liên kết với tracking ID hay lượt qua vạch camera.

## 5. Ma trận CRUD

| Dữ liệu / chức năng | Create | Read | Update | Delete |
|---|---|---|---|---|
| Cấu hình JSON | Tạo khi lưu lần đầu | Đọc lúc khởi động | Lưu thay đổi hoặc khôi phục mặc định | Không có chức năng xóa trong giao diện |
| Lịch giám sát | Tạo lịch | Liệt kê lịch trong giao diện | Sửa thông tin, ngày, giờ và trạng thái bật/tắt | Chỉ xóa khi lịch chưa có phiên lịch sử |
| Ngày áp dụng lịch | Lưu các ngày đã chọn | Đọc cùng lịch | Thay thế danh sách ngày khi lưu lịch | Xóa các ngày cũ khi cập nhật hoặc xóa lịch |
| Phiên giám sát | Bắt đầu thủ công hoặc tự động | Xem lịch sử và thống kê | Ghi thời điểm kết thúc | Không hỗ trợ xóa |
| Mẫu số người | Ghi mỗi giây khi phiên hoạt động và nhận diện không bị tạm dừng | Dùng để tính thống kê và CSV | Không hỗ trợ sửa | Không hỗ trợ xóa |
| Thành viên | Tạo khi khách đồng ý tham gia bằng mã | Tìm và xem số lượt ghé | Sửa tên hiển thị tùy chọn | Xóa cùng lịch sử lượt ghé |
| Lượt ghé thành viên | Nhân viên ghi nhận bằng mã | Xem lịch sử và ưu đãi đã cấp | Không hỗ trợ sửa | Xóa cùng hồ sơ thành viên |
| Báo cáo CSV | Tạo hoặc ghi đè tệp khi xuất | Mở tệp CSV bên ngoài ứng dụng | Không sửa trong ứng dụng | Không hỗ trợ xóa trong ứng dụng |

## 6. Sơ đồ tuần tự: nhận diện và ghi nhận phiên

```mermaid
sequenceDiagram
  actor User as Người dùng
  participant Main as main.py
  participant Settings as Cấu hình JSON
  participant API as FastAPI / WebcamMonitor
  participant Web as Dashboard web
  participant Camera as Webcam
  participant Detector as PersonDetector
  participant YOLO as Mô hình YOLOv8
  participant Capacity as CapacityMonitor
  participant Store as SessionStore / SQLite

  User->>Main: Chạy ứng dụng
  Main->>Settings: Đọc cấu hình
  Main->>Detector: Khởi tạo mô hình và tham số
  Main->>API: Khởi chạy web server và webcam monitor
  API->>Camera: Mở webcam

  loop Mỗi khung hình
    Camera-->>API: Khung hình
    API->>Detector: process_tracking_frame(frame)
    Detector->>YOLO: Dự đoán lớp person
    YOLO-->>Detector: Bounding boxes
    Detector-->>API: Khung hình đã chú thích và số người
    API->>Capacity: Cập nhật số đếm
    Capacity-->>API: Số đã làm mượt và trạng thái sức chứa
    opt Phiên đang chạy, nhận diện không tạm dừng và đã đến chu kỳ ghi mẫu
      API->>Store: Ghi mẫu số người và trạng thái
      Store->>Store: Lưu occupancy_samples
    end
    opt Đến chu kỳ kiểm tra lịch
      API->>Store: Đọc các lịch tuần
      Store-->>API: Lịch đã lưu
      API->>API: Kiểm tra lịch có hiệu lực theo giờ địa phương
      opt Có lịch bắt đầu hoặc kết thúc
        API->>Store: Bắt đầu hoặc kết thúc phiên
      end
    end
    API-->>Web: Cung cấp luồng hình và trạng thái qua HTTP
    Web-->>User: Hiển thị video, số người và cảnh báo
  end

  User->>Main: Dừng máy chủ (Ctrl+C)
  Main->>API: Chạy bước shutdown
  API->>Store: Kết thúc phiên đang hoạt động (nếu có)
  API->>Camera: Giải phóng webcam
```

## Ghi chú phạm vi

- Lịch hiện lặp theo các ngày trong tuần, dùng giờ địa phương và không qua nửa đêm. Ứng dụng và webcam phải tiếp tục chạy để lịch được kiểm tra.
- Số người là số người được nhìn thấy trong khung hình, không phải số người duy nhất hoặc dữ liệu điểm danh.
- Báo cáo và lịch sử chỉ áp dụng cho các phiên đã lưu trong SQLite; CSV được xuất cạnh cơ sở dữ liệu phiên.
