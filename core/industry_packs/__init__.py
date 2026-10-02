"""
Bộ intent mẫu theo lĩnh vực, lưu dưới dạng JSON để người không phải lập trình
viên cũng thêm/sửa được và không cần migration khi bổ sung lĩnh vực mới.

Mỗi file một lĩnh vực, schema xem docstring của core/intent_studio.py và test
`IndustryPackTests` (kiểm tra schema của toàn bộ pack trong CI).

Ví dụ câu khách nói được soạn sẵn thủ công — đây là dữ liệu quyết định bot có
nhận đúng ý khách hay không, nên khi bổ sung hãy viết đúng cách khách Việt Nam
thường nhắn (viết tắt, không dấu câu, sai chính tả nhẹ đều hợp lệ).
"""
