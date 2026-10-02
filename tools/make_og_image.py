"""
Dựng ảnh xem trước xã hội 1200x630 cho ChatDash.

Chạy lại mỗi khi đổi tiêu đề/mô tả SEO, vì chữ trong ảnh phải khớp với thẻ meta.
Máy không cần cài Pillow — chạy trong container tạm:

    docker run --rm --user "$(id -u):$(id -g)" \
      -v "$PWD":/app \
      -v "$PWD/tools/make_og_image.py":/make_og_image.py:ro \
      -v /usr/share/fonts/truetype/dejavu:/usr/share/fonts/truetype/dejavu:ro \
      -e HOME=/tmp python:3.11-slim \
      sh -c "pip install --quiet --target /tmp/pylibs pillow && \
             PYTHONPATH=/tmp/pylibs python /make_og_image.py"

Sau đó collectstatic sẽ đưa ảnh sang staticfiles khi container web khởi động.

DejaVu Sans được chọn vì nó phủ đủ dấu tiếng Việt; font hệ thống khác thường
thiếu các tổ hợp như "ả", "ạ", "ĩ".
"""
from PIL import Image, ImageDraw, ImageFont

W, H = 1200, 630

GROUND = (13, 46, 77)        # #0D2E4D  nền, đậm hơn brand một bậc
BRAND = (17, 68, 115)        # #114473  màu thật của sản phẩm
ACCENT = (90, 180, 236)      # #5AB4EC  lam sáng, cùng họ với brand nên không đánh nhau
TEXT = (244, 248, 252)       # #F4F8FC
MUTED = (147, 180, 206)      # #93B4CE

FONT_DIR = '/usr/share/fonts/truetype/dejavu'
BOLD = f'{FONT_DIR}/DejaVuSans-Bold.ttf'
REGULAR = f'{FONT_DIR}/DejaVuSans.ttf'

LOGO = '/app/core/static/svg/logochatbot.jpg'
OUT = '/app/core/static/img/og-cover.png'


def tracked(draw, xy, text, font, fill, tracking=0):
    """Vẽ chữ có giãn khoảng — Pillow không có letter-spacing sẵn."""
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += draw.textlength(ch, font=font) + tracking
    return x


def rounded_mask(size, radius):
    mask = Image.new('L', size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius, fill=255)
    return mask


img = Image.new('RGB', (W, H), GROUND)
draw = ImageDraw.Draw(img)

# --- Panel brand chạy dọc cạnh phải, giữ khối chữ bên trái thoáng ------------
panel_x = 762
draw.rectangle([panel_x, 0, W, H], fill=BRAND)
# Đường phân giới mảnh bằng màu nhấn: chi tiết duy nhất có độ tương phản cao,
# đủ để mắt bắt được cấu trúc hai cột ở kích thước thumbnail.
draw.rectangle([panel_x, 0, panel_x + 3, H], fill=ACCENT)

# --- Ba khung hội thoại xếp lớp, mờ dần về sau ------------------------------
overlay = Image.new('RGBA', (W, H), (0, 0, 0, 0))
od = ImageDraw.Draw(overlay)
for i, (dx, dy, alpha) in enumerate(((72, 253, 26), (44, 217, 42), (16, 181, 255))):
    box = [panel_x + dx, dy, panel_x + dx + 300, dy + 196]
    if i < 2:
        od.rounded_rectangle(box, 26, fill=(255, 255, 255, alpha))
    else:
        od.rounded_rectangle(box, 26, fill=(255, 255, 255, 20),
                             outline=(255, 255, 255, 90), width=2)
img = Image.alpha_composite(img.convert('RGBA'), overlay).convert('RGB')
draw = ImageDraw.Draw(img)

# --- Logo thật của sản phẩm, bo góc, đặt trong khung trên cùng ---------------
logo = Image.open(LOGO).convert('RGB')
side = 150
logo = logo.resize((side, side), Image.LANCZOS)
lx, ly = panel_x + 16 + (300 - side) // 2, 181 + (196 - side) // 2
img.paste(logo, (lx, ly), rounded_mask((side, side), 24))

# --- Khối chữ bên trái ------------------------------------------------------
f_eyebrow = ImageFont.truetype(BOLD, 21)
f_head = ImageFont.truetype(BOLD, 63)
f_tag = ImageFont.truetype(REGULAR, 26)
f_foot = ImageFont.truetype(REGULAR, 22)

left = 74
tracked(draw, (left, 128), 'CHATDASH', f_eyebrow, ACCENT, tracking=5.5)

y = 184
for line in ('Quản lý hội thoại', 'đa kênh'):
    draw.text((left, y), line, font=f_head, fill=TEXT)
    y += 76

# Gạch ngắn bằng màu nhấn, ngăn tiêu đề và phần mô tả dính vào nhau.
draw.rectangle([left, y + 26, left + 76, y + 30], fill=ACCENT)

y += 62
for line in ('Facebook · Zalo · Website trên một màn hình.',
             'Chatbot AI theo lĩnh vực + Sales CRM.'):
    draw.text((left, y), line, font=f_tag, fill=MUTED)
    y += 38

draw.text((left, H - 66), 'asa.arar.vn', font=f_foot, fill=MUTED)

img.save(OUT, 'PNG', optimize=True)
print(f'đã ghi {OUT}  {img.size[0]}x{img.size[1]}')
