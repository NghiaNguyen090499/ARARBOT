"""
Encryption utilities for sensitive data (tokens, secrets)
Sử dụng Fernet (symmetric encryption) từ cryptography library
"""
import base64
import os
from django.conf import settings
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC


def get_encryption_key():
    """
    Lấy encryption key từ settings hoặc tạo mới
    
    Key được lưu trong settings.ENCRYPTION_KEY hoặc tạo từ SECRET_KEY
    """
    # Ưu tiên lấy từ settings
    if hasattr(settings, 'ENCRYPTION_KEY') and settings.ENCRYPTION_KEY:
        return settings.ENCRYPTION_KEY.encode()
    
    # Fallback: tạo từ SECRET_KEY
    secret_key = settings.SECRET_KEY.encode()
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b'chatdash_encryption_salt',  # Fixed salt - trong production nên random
        iterations=100000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(secret_key))
    return key


def encrypt_token(token):
    """
    Mã hóa token
    
    Args:
        token: Token cần mã hóa (string)
        
    Returns:
        str: Token đã mã hóa (base64 encoded)
    """
    if not token:
        return ''
    
    try:
        key = get_encryption_key()
        f = Fernet(key)
        encrypted = f.encrypt(token.encode())
        return encrypted.decode()
    except Exception as e:
        # Nếu lỗi, trả về token gốc (không mã hóa) - không nên xảy ra trong production
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"Error encrypting token: {e}")
        return token


def decrypt_token(encrypted_token):
    """
    Giải mã token
    
    Args:
        encrypted_token: Token đã mã hóa (string)
        
    Returns:
        str: Token đã giải mã
    """
    if not encrypted_token:
        return ''
    
    try:
        key = get_encryption_key()
        f = Fernet(key)
        decrypted = f.decrypt(encrypted_token.encode())
        return decrypted.decode()
    except Exception as e:
        # Nếu lỗi, có thể token chưa được mã hóa (backward compatibility)
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(f"Error decrypting token (may be unencrypted): {e}")
        return encrypted_token  # Trả về token gốc nếu không giải mã được


class EncryptedTextField(models.TextField):
    """
    Custom field để tự động mã hóa/giải mã token
    """
    def from_db_value(self, value, expression, connection):
        """Giải mã khi đọc từ database"""
        if value is None:
            return value
        return decrypt_token(value)
    
    def to_python(self, value):
        """Giải mã khi convert sang Python"""
        if isinstance(value, str):
            return decrypt_token(value)
        return value
    
    def get_prep_value(self, value):
        """Mã hóa trước khi lưu vào database"""
        if value is None:
            return value
        return encrypt_token(value)

