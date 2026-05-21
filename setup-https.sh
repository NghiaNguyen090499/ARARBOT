#!/bin/bash

# ChatDash HTTPS Setup Script
# Run: sudo bash setup-https.sh

set -e

echo "🔒 ChatDash HTTPS Setup"
echo "======================="
echo ""

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

print_success() {
    echo -e "${GREEN}✅ $1${NC}"
}

print_info() {
    echo -e "${YELLOW}ℹ️  $1${NC}"
}

print_error() {
    echo -e "${RED}❌ $1${NC}"
}

# Check if running as root
if [ "$EUID" -ne 0 ]; then 
    print_error "Please run as root: sudo bash setup-https.sh"
    exit 1
fi

# Server configuration
SERVER_IP="160.191.48.144"
SERVER_PORT="8004"
PROJECT_DIR="/var/www/chatdash"
SSL_DIR="/etc/ssl/chatdash"

print_info "Setting up HTTPS for $SERVER_IP:$SERVER_PORT"
echo ""

# Step 1: Create SSL directory
echo "📁 Step 1: Creating SSL directory..."
mkdir -p "$SSL_DIR"
print_success "SSL directory created: $SSL_DIR"
echo ""

# Step 2: Generate self-signed certificate
echo "🔐 Step 2: Generating self-signed certificate..."
cd "$SSL_DIR"

# Generate private key
openssl genrsa -out chatdash.key 2048
print_success "Private key generated"

# Generate certificate
openssl req -new -x509 -key chatdash.key -out chatdash.crt -days 365 \
    -subj "/C=VN/ST=HCM/L=HCM/O=MobileCity/OU=IT/CN=$SERVER_IP" \
    -addext "subjectAltName=IP:$SERVER_IP,DNS:$SERVER_IP"
print_success "Certificate generated"

# Set permissions
chmod 600 chatdash.key
chmod 644 chatdash.crt
print_success "Permissions set"
echo ""

# Step 3: Create Nginx configuration
echo "⚙️  Step 3: Creating Nginx configuration..."

cat > /etc/nginx/sites-available/chatdash << EOF
# HTTP to HTTPS redirect
server {
    listen 80;
    server_name $SERVER_IP;
    return 301 https://\$server_name\$request_uri;
}

# HTTPS server
server {
    listen 443 ssl http2;
    server_name $SERVER_IP;

    # SSL Configuration
    ssl_certificate $SSL_DIR/chatdash.crt;
    ssl_certificate_key $SSL_DIR/chatdash.key;
    
    # SSL Security
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers ECDHE-RSA-AES256-GCM-SHA512:DHE-RSA-AES256-GCM-SHA512:ECDHE-RSA-AES256-GCM-SHA384:DHE-RSA-AES256-GCM-SHA384;
    ssl_prefer_server_ciphers off;
    ssl_session_cache shared:SSL:10m;
    ssl_session_timeout 10m;

    # Security Headers
    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Frame-Options SAMEORIGIN always;
    add_header X-Content-Type-Options nosniff always;
    add_header X-XSS-Protection "1; mode=block" always;
    add_header Cross-Origin-Opener-Policy same-origin always;
    add_header Cross-Origin-Embedder-Policy unsafe-none always;

    # Django Application
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_redirect off;
        
        # WebSocket support
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
    }

    # Static Files
    location /static/ {
        alias $PROJECT_DIR/staticfiles/;
        expires 30d;
        add_header Cache-Control "public, immutable";
    }

    # Media Files
    location /media/ {
        alias $PROJECT_DIR/media/;
    }

    # Logging
    access_log /var/log/nginx/chatdash_ssl_access.log;
    error_log /var/log/nginx/chatdash_ssl_error.log;
}
EOF

print_success "Nginx configuration created"
echo ""

# Step 4: Enable site
echo "🔗 Step 4: Enabling Nginx site..."
ln -sf /etc/nginx/sites-available/chatdash /etc/nginx/sites-enabled/
print_success "Site enabled"
echo ""

# Step 5: Test Nginx configuration
echo "🧪 Step 5: Testing Nginx configuration..."
if nginx -t; then
    print_success "Nginx configuration is valid"
else
    print_error "Nginx configuration test failed"
    exit 1
fi
echo ""

# Step 6: Restart Nginx
echo "🔄 Step 6: Restarting Nginx..."
systemctl restart nginx
print_success "Nginx restarted"
echo ""

# Step 7: Update Django settings
echo "⚙️  Step 7: Updating Django settings..."
if [ -f "$PROJECT_DIR/chatdash/settings.py" ]; then
    # Backup original settings
    cp "$PROJECT_DIR/chatdash/settings.py" "$PROJECT_DIR/chatdash/settings.py.backup.$(date +%Y%m%d_%H%M%S)"
    
    # Add HTTPS settings if not present
    if ! grep -q "CSRF_COOKIE_SECURE" "$PROJECT_DIR/chatdash/settings.py"; then
        cat >> "$PROJECT_DIR/chatdash/settings.py" << 'EOF'

# HTTPS Settings
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
EOF
        print_success "HTTPS settings added to Django"
    else
        print_info "HTTPS settings already present"
    fi
else
    print_error "Django settings file not found at $PROJECT_DIR/chatdash/settings.py"
fi
echo ""

# Step 8: Update CSRF_TRUSTED_ORIGINS
echo "🔐 Step 8: Updating CSRF trusted origins..."
if [ -f "$PROJECT_DIR/chatdash/settings.py" ]; then
    # Add HTTPS origins if not present
    if ! grep -q "https://$SERVER_IP" "$PROJECT_DIR/chatdash/settings.py"; then
        sed -i "/CSRF_TRUSTED_ORIGINS = \[/a\\
    'https://$SERVER_IP',\\
    'https://$SERVER_IP:$SERVER_PORT'," "$PROJECT_DIR/chatdash/settings.py"
        print_success "HTTPS origins added to CSRF_TRUSTED_ORIGINS"
    else
        print_info "HTTPS origins already present"
    fi
fi
echo ""

# Step 9: Restart Django service
echo "🔄 Step 9: Restarting Django service..."
if systemctl list-units --type=service | grep -q "chatdash"; then
    systemctl restart chatdash
    print_success "Django service restarted"
else
    print_info "Django systemd service not found"
    print_info "Please restart Django manually: python manage.py runserver 0.0.0.0:8000"
fi
echo ""

# Step 10: Test HTTPS connection
echo "🧪 Step 10: Testing HTTPS connection..."
sleep 2

if curl -k -s -o /dev/null -w "%{http_code}" "https://$SERVER_IP/" | grep -q "200\|301\|302"; then
    print_success "HTTPS connection successful"
else
    print_error "HTTPS connection failed"
    print_info "Check Nginx logs: tail -f /var/log/nginx/chatdash_ssl_error.log"
fi
echo ""

# Success summary
echo "==============================="
print_success "HTTPS Setup Complete!"
echo ""
echo "📊 Setup Summary:"
echo "  • SSL Certificate: Generated ✅"
echo "  • Nginx Config: Created ✅"
echo "  • Site Enabled: Yes ✅"
echo "  • Django Settings: Updated ✅"
echo "  • Services Restarted: Yes ✅"
echo ""
echo "🌐 Access your application:"
echo "  • HTTPS: https://$SERVER_IP/"
echo "  • HTTP: http://$SERVER_IP/ (redirects to HTTPS)"
echo ""
echo "⚠️  Browser Security Warning:"
echo "  • Browser will show 'Not Secure' warning for self-signed certificate"
echo "  • Click 'Advanced' → 'Proceed to $SERVER_IP (unsafe)'"
echo "  • This is normal for self-signed certificates"
echo ""
echo "📋 Useful Commands:"
echo "  • View Nginx logs: tail -f /var/log/nginx/chatdash_ssl_error.log"
echo "  • Test SSL: openssl x509 -in $SSL_DIR/chatdash.crt -text -noout"
echo "  • Restart Nginx: systemctl restart nginx"
echo "  • Restart Django: systemctl restart chatdash"
echo ""
echo "🔒 Security Notes:"
echo "  • Self-signed certificate is for development/testing"
echo "  • For production, use Let's Encrypt: certbot --nginx -d your-domain.com"
echo "  • Certificate expires in 365 days"
echo ""
print_success "All done! 🎉"

