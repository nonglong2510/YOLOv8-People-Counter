# Giám sát và đếm người thời gian thực bằng YOLOv8 trên web

Ứng dụng dùng YOLOv8 để nhận diện, đếm người từ webcam và quản lý hoạt động giám sát nhà hàng trên dashboard web chạy cục bộ. Dashboard web là giao diện duy nhất; OpenCV vẫn được dùng để mở webcam và xử lý khung hình.

Bản hiện tại không xử lý ảnh tĩnh hay video lưu trên máy; mục tiêu là **camera thời gian thực** theo đúng yêu cầu của đề tài.

## Mục tiêu

- Mở webcam trên máy tính.
- Dùng YOLOv8 để phát hiện lớp `person`.
- Hiển thị video, bounding box, số người trong khung hình hiện tại và FPS trên dashboard web.
- So sánh số người trong frame với sức chứa phòng và hiển thị trạng thái bình thường, gần ngưỡng, đạt ngưỡng hoặc vượt ngưỡng.
- Ghi nhận phiên giám sát, lưu mẫu số người đã làm mượt mỗi giây và xem lại các phiên gần đây.
- Tổng hợp số người trung bình/cao nhất và thời lượng quan sát ở trạng thái gần/đạt/vượt sức chứa; xuất báo cáo CSV.
- Xem báo cáo web theo 7, 30 hoặc 90 ngày với tổng phiên, lượt vào, trung bình/cao nhất và biểu đồ theo ngày.
- Tạo lịch lặp theo các ngày trong tuần để tự động bắt đầu/kết thúc phiên giám sát.
- Quản lý thành viên tự nguyện bằng mã, ghi nhận lượt ghé thủ công và áp dụng ưu đãi chào mừng/lượt thứ 5.
- Tạm dừng/tiếp tục nhận diện bằng nút trên dashboard web.
- Dừng chương trình bằng `Ctrl+C` tại terminal đang chạy máy chủ.
- Đếm thử nghiệm lượt vào/ra qua vạch bằng tracking ID tạm thời; kết quả có thể sai khi bị che khuất hoặc tracker đổi ID.
- Làm nền tảng cho các bước tiếp theo như đánh giá độ chính xác, phân quyền nhân viên và tích hợp POS.

## Yêu cầu

- Python 3.10 hoặc 3.11
- VS Code
- Webcam máy tính hoặc camera được Windows nhận diện như webcam
- GPU không bắt buộc; `yolov8n.pt` có thể chạy trên CPU

## Cài đặt

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Nếu không kích hoạt được venv, bạn có thể dùng:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Chạy ứng dụng web

```powershell
python main.py
```

Sau khi máy chủ khởi động, mở `http://127.0.0.1:8000`. Có thể đổi cổng bằng `--port`, ví dụ `python main.py --port 8080`. Dashboard hỗ trợ xem camera, ID theo dõi tạm thời, vẽ vạch đếm lượt vào/ra, trạng thái sức chứa, tạm dừng/tiếp tục, quản lý phiên thủ công, lịch lặp theo tuần, báo cáo và chương trình thành viên. Ứng dụng và camera phải tiếp tục chạy để lịch tự động hoạt động.

Nếu máy có nhiều webcam, chọn chỉ số thiết bị:

```powershell
python main.py --camera-index 0
```

Tùy chỉnh model, ngưỡng tin cậy, kích thước ảnh đầu vào và sức chứa:

```powershell
python main.py --camera-index 0 --model yolov8n.pt --confidence 0.35 --image-size 640 --capacity-limit 30
```

Các tham số:

- `--camera-index`: chỉ số webcam (0, 1, 2,...)
- `--model`: đường dẫn model Ultralytics (mặc định `yolov8n.pt`)
- `--confidence`: ngưỡng phát hiện, từ 0 đến 1
- `--image-size`: kích thước khung để chạy YOLO
- `--capacity-limit`: sức chứa tối đa phòng (mặc định 30)
- `--port`: cổng dashboard web (mặc định 8000)
- `--interface web`: tùy chọn tương thích; web là giao diện duy nhất được hỗ trợ.

## Giao diện và điều khiển

### Dashboard web

- Mở `http://127.0.0.1:8000` sau khi chạy `python main.py`.
- Xem camera trực tiếp, số người, sức chứa, FPS; tạm dừng/tiếp tục nhận diện.
- Bản web hiển thị ID tracking tạm thời trên từng khung hình và các ID đang thấy. ID có thể đổi khi mất dấu hoặc khởi động lại, không được lưu và không dùng để nhận ra khách ở lần ghé sau.
- Ở trang giám sát trực tiếp, chọn **Vẽ vạch đếm**, nhấn hai điểm tạo vạch qua cửa, rồi nhấn một điểm ở phía trong nhà hàng. Kiểm tra mũi tên xanh chỉ vào trong trước khi lưu.
- Vạch đếm được lưu trong SQLite và không thể thay đổi khi phiên đang chạy. Số lượt vào/ra chỉ được ghi trong phiên, xuất hiện ở lịch sử và CSV.
- Bộ đếm dùng điểm chân của tracking ID, bỏ qua vùng sát vạch và yêu cầu ID ở phía mới ít nhất hai khung hình liên tiếp. Người bị che khuất hoặc tracker đổi ID vẫn có thể gây thiếu/thừa lượt.
- Trang **Phiên giám sát** hỗ trợ bắt đầu/kết thúc phiên thủ công, xem tối đa 20 phiên gần nhất và tải CSV.
- Trang **Báo cáo** tổng hợp phiên, lượt qua cửa và số người quan sát được theo ngày trong khoảng 7/30/90 ngày; CSV vẫn bao gồm toàn bộ phiên đã lưu.
- Trang **Tổng quan** hiển thị số người hiện tại, sức chứa, phiên đang ghi, lượt vào/ra hôm nay và năm phiên gần nhất.
- Trang **Cài đặt** cho phép thay đổi và lưu giới hạn sức chứa; để bảo đảm dữ liệu phiên nhất quán, cần kết thúc phiên hiện tại trước khi đổi.
- Chạy `python seed_demo_data.py` để thêm 90 ngày dữ liệu minh họa vào CSDL ứng dụng. Bộ mẫu gồm 180 phiên và được đánh dấu riêng; `python seed_demo_data.py --remove` chỉ xóa lô này, còn `python seed_demo_data.py --reset` tạo lại lô.
- Trang **Lịch tự động** hỗ trợ tạo, chỉnh sửa, bật/tắt và xóa lịch tuần. Không thể xóa lịch đã có phiên lịch sử.
- Lịch được kiểm tra khi ứng dụng và camera đang chạy. Có thể kết thúc phiên theo lịch sớm bằng nút **Kết thúc phiên**; phiên được lưu ngay để xuất CSV và không tự khởi động lại trong ca đó, kể cả khi ứng dụng khởi động lại. Lịch vẫn hoạt động ở lần kế tiếp.
- Trang **Khách hàng & ưu đãi** lưu mã thành viên tự nguyện và tên hiển thị tùy chọn; không lưu số điện thoại, không nhận diện khuôn mặt. Nhân viên ghi lượt ghé riêng với camera; lượt đầu nhận ưu đãi chào mừng, mỗi lượt thứ 5 nhận ưu đãi thân thiết. Có thể sửa tên hoặc xóa hồ sơ cùng lịch sử lượt ghé.
- Các lượt khách trong chương trình thành viên chưa tự đồng bộ với lượt qua vạch, POS hoặc thanh toán; không dùng số đếm camera để suy ra khách duy nhất.
- Chọn webcam và tùy chỉnh model, confidence, image size hoặc sức chứa cho lần chạy bằng các tùy chọn dòng lệnh; camera index không đổi giữa lúc chạy.
- Cài đặt nằm trong `%APPDATA%\AIHumanDetected\settings.json`; dữ liệu phiên, báo cáo và thành viên nằm trong `%APPDATA%\AIHumanDetected\sessions.sqlite3` trên Windows.
- CSV được lưu cạnh cơ sở dữ liệu phiên. Các tham số dòng lệnh ghi đè cấu hình đã lưu trong lần chạy hiện tại.

Trạng thái sức chứa dựa trên trung vị trượt của năm khung hình gần nhất và chỉ đổi sau khi ba khung hình liên tiếp xác nhận trạng thái mới. Các mức gồm **Bình thường**, **Gần ngưỡng** (từ 80% sức chứa), **Đạt ngưỡng** và **Vượt ngưỡng**. Số người hiện tại là kết quả trực tiếp của model; thẻ sức chứa dùng số đã làm mượt. Đây chỉ là ước lượng người nhìn thấy, không phải điểm danh hay số khách duy nhất.

## Cơ sở dữ liệu và dữ liệu mẫu

Ứng dụng lưu dữ liệu bằng **SQLite**, không dùng MySQL/MariaDB. Trên Windows, cơ sở dữ liệu mặc định ở `%APPDATA%\AIHumanDetected\sessions.sqlite3`; có thể mở tệp này bằng DB Browser for SQLite để xem dữ liệu. XAMPP/phpMyAdmin không mở trực tiếp được tệp SQLite. Nên dừng ứng dụng trước khi sao chép hoặc chỉnh sửa cơ sở dữ liệu; không sửa schema thủ công.

Để tạo dữ liệu mẫu cho báo cáo:

```powershell
python seed_demo_data.py
```

Lệnh tạo 180 phiên và các mẫu số người trong 90 ngày gần nhất. Dữ liệu được gắn mã lô riêng; chạy lại dùng `--reset` để tạo lại hoặc `--remove` để xóa riêng lô dữ liệu mẫu. Có thể chỉ định tệp SQLite khác bằng `--database "đường-dẫn-tới-tệp.sqlite3"`.

Ứng dụng và dữ liệu mặc định chạy/lưu cục bộ; máy chủ chỉ bind vào `127.0.0.1`. Không đưa cơ sở dữ liệu hoặc thông tin cá nhân thực lên Git.

## Kiểm thử

```powershell
python -m unittest discover -s tests -v
```

## Hạn chế và hướng phát triển tiếp theo

1. Đánh giá định lượng số đếm và FPS trong nhiều điều kiện ánh sáng, khoảng cách và che khuất.
2. Cải thiện độ chính xác của tracking và đếm qua vạch trong tình huống đông người hoặc bị che khuất.
3. Bổ sung phân quyền nhân viên, nhiều phòng/camera, quy trình ưu đãi và tích hợp POS trước khi triển khai thực tế.

## Lưu ý thiết kế

- Số người hiện tại là **ước lượng số người nhìn thấy trong khung hình**, không phải điểm danh hoặc số người duy nhất.
- Trạng thái gần ngưỡng bắt đầu từ 80% sức chứa; đạt ngưỡng và vượt ngưỡng được hiển thị riêng.
- Kết quả có thể bị ảnh hưởng bởi ánh sáng, góc camera và việc người bị che khuất.
- Tracking ID và bộ đếm vạch mới là nguyên mẫu; cần đo độ chính xác trong góc camera nhà hàng, đặc biệt khi đông người hoặc bị che khuất.
- Báo cáo phiên lưu mẫu số người nhìn thấy và số lần ID tracking xác nhận đi qua vạch. Lượt qua vạch có thể gồm nhân viên; đây chưa phải số khách duy nhất hoặc số giao dịch.
- ID tạm không nhận diện khách hàng, không nối qua các lần ghé và không được lưu vào cơ sở dữ liệu.

## Sơ đồ hệ thống

Các sơ đồ phân cấp chức năng, Use Case, quan hệ dữ liệu, ERD, CRUD và tuần tự được mô tả bằng Mermaid tại [docs/diagrams.md](./docs/diagrams.md).
