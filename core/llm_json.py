"""
Gỡ JSON ra khỏi câu trả lời của một mô hình ngôn ngữ.

Ngay cả khi request đã khai ``response_format``/``json_schema``, mỗi nhà cung
cấp vẫn trả về một kiểu khác nhau: có bên trả JSON trần, có bên bọc trong
```json ... ```, có bên thêm một câu dẫn trước dấu ngoặc mở. Chỗ này là nơi duy
nhất trong repo biết cách chịu đựng cả ba, để mỗi nơi gọi mô hình không tự viết
lại một bản riêng - và không tự viết sai một bản riêng.
"""
import json


def parse_json_object(content):
    """
    Object JSON đọc được từ ``content``.

    Raise ``json.JSONDecodeError`` khi không có gì cứu được - nơi gọi quyết định
    đó là lỗi chết người hay chỉ là một lượt bỏ qua.
    """
    text = (content or "").strip()

    # Hàng rào ```json ... ``` quanh JSON.
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Mô hình nói một câu rồi mới tới JSON: lấy từ ngoặc mở đầu tiên tới
        # ngoặc đóng cuối cùng.
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(text[start : end + 1])
        raise
