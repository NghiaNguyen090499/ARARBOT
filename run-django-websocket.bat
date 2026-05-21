@echo off
echo Starting Chat Dashboard with Django runserver (WebSocket support)...
echo.
echo This uses Django's built-in runserver with WebSocket support
echo.
python manage.py runserver 0.0.0.0:8000
pause

