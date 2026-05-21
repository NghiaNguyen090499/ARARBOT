#!/bin/bash
echo "Starting Chat Dashboard with WebSocket support..."
echo ""
echo "Make sure you have installed:"
echo "- daphne: pip install daphne"
echo "- channels: pip install channels"
echo ""
echo "Setting Django settings module..."
export DJANGO_SETTINGS_MODULE=chatdash.settings
echo ""
echo "Starting server on http://127.0.0.1:8000"
echo "WebSocket will be available at ws://127.0.0.1:8000/ws/"
echo ""
daphne -b 0.0.0.0 -p 8000 chatdash.asgi:application
