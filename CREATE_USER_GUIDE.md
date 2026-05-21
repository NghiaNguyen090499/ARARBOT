# Hướng dẫn tạo tài khoản người dùng

## Tạo tài khoản quản trị (Superuser)

```bash
python manage.py createsuperuser
```

Sau đó nhập thông tin:
- **Tên đăng nhập**: admin (hoặc tên bạn muốn)
- **Email**: admin@example.com (có thể bỏ qua)
- **Mật khẩu**: nhập mật khẩu an toàn

## Tạo tài khoản người dùng thường

### Cách 1: Qua Django Shell

```bash
python manage.py shell
```

Sau đó chạy code Python:

```python
from django.contrib.auth.models import User

# Tạo user mới
user = User.objects.create_user(
    username='agent1',
    email='agent1@mobilecity.vn',
    password='password123',
    first_name='Nguyễn',
    last_name='Văn A'
)

print(f"✅ Đã tạo tài khoản: {user.username}")
```

### Cách 2: Qua Django Admin

1. Truy cập: http://127.0.0.1:8000/admin
2. Đăng nhập bằng tài khoản superuser
3. Vào mục **Users** → **Add User**
4. Nhập thông tin và lưu

## Danh sách tài khoản mẫu

Bạn có thể tạo sẵn các tài khoản sau:

| Tên đăng nhập | Mật khẩu | Vai trò |
|--------------|----------|---------|
| admin | admin123 | Quản trị viên |
| agent1 | agent123 | Nhân viên CSKH |
| agent2 | agent123 | Nhân viên CSKH |
| supervisor | super123 | Giám sát viên |

## Script tự động tạo tài khoản

Tạo file `create_sample_users.py`:

```python
from django.contrib.auth.models import User

users = [
    {'username': 'admin', 'password': 'admin123', 'is_superuser': True, 'is_staff': True},
    {'username': 'agent1', 'password': 'agent123', 'is_staff': False},
    {'username': 'agent2', 'password': 'agent123', 'is_staff': False},
    {'username': 'supervisor', 'password': 'super123', 'is_staff': True},
]

for user_data in users:
    username = user_data['username']
    if User.objects.filter(username=username).exists():
        print(f"⚠️  Tài khoản {username} đã tồn tại")
        continue
    
    user = User.objects.create_user(
        username=username,
        password=user_data['password'],
        is_superuser=user_data.get('is_superuser', False),
        is_staff=user_data.get('is_staff', False)
    )
    print(f"✅ Đã tạo tài khoản: {username}")

print("\n🎉 Hoàn thành!")
```

Chạy script:

```bash
python manage.py shell < create_sample_users.py
```

## Đổi mật khẩu

```bash
python manage.py changepassword <username>
```

## Xóa tài khoản

Qua Django Shell:

```python
from django.contrib.auth.models import User
User.objects.filter(username='agent1').delete()
```

## Kiểm tra danh sách tài khoản

```bash
python manage.py shell
```

```python
from django.contrib.auth.models import User

for user in User.objects.all():
    print(f"- {user.username} ({'Admin' if user.is_superuser else 'User'})")
```

## Lưu ý bảo mật

⚠️ **QUAN TRỌNG**: 
- Đổi mật khẩu mặc định trước khi đưa vào production
- Không sử dụng mật khẩu đơn giản như "123456"
- Bật xác thực 2 yếu tố nếu có thể
- Giới hạn quyền truy cập theo vai trò




