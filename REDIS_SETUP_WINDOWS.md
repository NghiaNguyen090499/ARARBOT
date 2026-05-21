# 🔧 Cài Đặt Redis cho Windows

## ⚠️ Vấn Đề

Redis không có bản chính thức cho Windows. Bạn có 3 lựa chọn:

---

## ✅ Lựa Chọn 1: Dùng WSL2 (Khuyến Nghị)

### Bước 1: Cài WSL2
```bash
# Mở PowerShell as Administrator
wsl --install
```

### Bước 2: Cài Redis trong WSL2
```bash
# Trong WSL2 terminal
sudo apt-get update
sudo apt-get install redis-server

# Chạy Redis
redis-server
```

### Bước 3: Kết nối từ Windows
```bash
# Trong Windows PowerShell
redis-cli -h localhost -p 6379 ping
```

---

## ✅ Lựa Chọn 2: Dùng Docker

### Bước 1: Cài Docker Desktop
- Download: https://www.docker.com/products/docker-desktop

### Bước 2: Chạy Redis Container
```bash
docker run -d -p 6379:6379 redis:latest
```

### Bước 3: Kiểm Tra
```bash
redis-cli ping
# Phải trả về: PONG
```

---

## ✅ Lựa Chọn 3: Dùng Memurai (Windows Native)

### Bước 1: Download Memurai
- https://www.memurai.com/

### Bước 2: Cài Đặt
- Chạy installer
- Chọn "Install as Service"

### Bước 3: Kiểm Tra
```bash
redis-cli ping
# Phải trả về: PONG
```

---

## 🚀 Cách Nhanh Nhất: Dùng Docker

### 1. Cài Docker Desktop
- Download: https://www.docker.com/products/docker-desktop
- Cài đặt và restart

### 2. Chạy Redis
```bash
docker run -d -p 6379:6379 --name redis redis:latest
```

### 3. Kiểm Tra
```bash
redis-cli ping
```

### 4. Dừng Redis
```bash
docker stop redis
```

### 5. Khởi Động Lại
```bash
docker start redis
```

---

## 🔄 Nếu Bạn Không Muốn Dùng Redis

Bạn có thể dùng **In-Memory Channel Layer** (chỉ cho development):

### Cập Nhật settings.py

```python
CHANNEL_LAYERS = {
    'default': {
        'BACKEND': 'channels.layers.InMemoryChannelLayer'
    }
}
```

⚠️ **Lưu ý**: In-Memory Channel Layer chỉ hoạt động với 1 worker process. Không phù hợp cho production.

---

## 📋 Tóm Tắt

| Lựa Chọn | Ưu Điểm | Nhược Điểm | Khuyến Nghị |
|----------|---------|-----------|-----------|
| **WSL2** | Native Linux | Phức tạp | ⭐⭐⭐ |
| **Docker** | Dễ, Portable | Cần Docker | ⭐⭐⭐⭐ |
| **Memurai** | Windows Native | Phải trả tiền | ⭐⭐ |
| **In-Memory** | Không cần setup | Dev only | ⭐ |

---

## 🎯 Khuyến Nghị

### Cho Development:
👉 **Dùng Docker** (nhanh nhất)

### Cho Production:
👉 **Dùng Redis Server** (Linux/Cloud)

---

## 🚀 Bắt Đầu Ngay

### Nếu bạn có Docker:
```bash
docker run -d -p 6379:6379 redis:latest
python manage.py runserver
```

### Nếu bạn không có Redis:
```python
# Cập nhật settings.py
CHANNEL_LAYERS = {
    'default': {
        'BACKEND': 'channels.layers.InMemoryChannelLayer'
    }
}
```

---

## ✅ Kiểm Tra Redis

```bash
# Kiểm tra kết nối
redis-cli ping
# Phải trả về: PONG

# Kiểm tra info
redis-cli info
```

---

**Chọn 1 trong 3 lựa chọn trên để tiếp tục!**

