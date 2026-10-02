#!/bin/bash
# Script to collect static files for production

echo "🔧 Collecting static files..."

# Find Python executable
if command -v python3 &> /dev/null; then
    PYTHON_CMD="python3"
elif command -v python &> /dev/null; then
    PYTHON_CMD="python"
else
    echo "❌ Python not found! Please install Python 3."
    exit 1
fi

echo "✅ Using Python: $PYTHON_CMD"
$PYTHON_CMD --version

# Find and activate virtualenv
VENV_ACTIVATED=false
for venv_dir in "venv" "env" ".venv" "dashboard-env"; do
    if [ -d "$venv_dir" ] && [ -f "$venv_dir/bin/activate" ]; then
        source "$venv_dir/bin/activate"
        echo "✅ Virtualenv activated: $venv_dir"
        VENV_ACTIVATED=true
        break
    fi
done

if [ "$VENV_ACTIVATED" = false ]; then
    echo "⚠️  No virtualenv found, using system Python"
fi

# Collect static files
echo "📦 Running collectstatic..."
# Ignore patterns are centralised in chatdash/staticfiles.py so every
# invocation - from any deploy script - inherits them.
$PYTHON_CMD manage.py collectstatic --noinput

if [ $? -eq 0 ]; then
    echo "✅ Static files collected successfully!"
    echo "📁 Files are in: $($PYTHON_CMD manage.py shell -c "from django.conf import settings; print(settings.STATIC_ROOT)")"
    
    # Show file count
    STATIC_ROOT=$($PYTHON_CMD manage.py shell -c "from django.conf import settings; print(settings.STATIC_ROOT)" 2>/dev/null)
    if [ -d "$STATIC_ROOT" ]; then
        FILE_COUNT=$(find "$STATIC_ROOT" -type f | wc -l)
        echo "📊 Total files: $FILE_COUNT"
        
        # Check if widget file exists
        if [ -f "$STATIC_ROOT/js/mobilecity-widget-embed.js" ]; then
            echo "✅ Widget file found: $STATIC_ROOT/js/mobilecity-widget-embed.js"
            FILE_SIZE=$(du -h "$STATIC_ROOT/js/mobilecity-widget-embed.js" | cut -f1)
            echo "📦 File size: $FILE_SIZE"
        else
            echo "❌ Widget file NOT found!"
        fi
    fi
else
    echo "❌ Failed to collect static files!"
    exit 1
fi

echo ""
echo "📝 Next steps:"
echo "1. Configure Nginx/Apache to serve /static/ from: $STATIC_ROOT"
echo "2. Test: https://chat.mobilecity.vn/static/js/mobilecity-widget-embed.js"
echo "3. Restart web server if needed"

