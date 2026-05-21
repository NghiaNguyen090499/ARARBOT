@echo off
REM Quick start script for Windows
REM Usage: run.bat

echo ========================================
echo   Chat Dashboard - Quick Start
echo ========================================
echo.

REM Check if venv exists
if not exist "venv\" (
    echo Creating virtual environment...
    python -m venv venv
    echo.
)

REM Activate venv
echo Activating virtual environment...
call venv\Scripts\activate.bat
echo.

REM Check if requirements installed
pip show Django >nul 2>&1
if errorlevel 1 (
    echo Installing dependencies...
    pip install -r requirements.txt
    echo.
)

REM Check if .env exists
if not exist ".env" (
    echo Creating .env file...
    copy .env.example .env
    echo.
    echo Please edit .env file with your configuration!
    echo Press any key to continue...
    pause >nul
)

REM Run migrations if needed
if not exist "db.sqlite3" (
    echo Running migrations...
    python manage.py migrate
    echo.
    
    echo.
    echo Do you want to create a superuser? (Y/N)
    set /p create_user=
    if /i "%create_user%"=="Y" (
        python manage.py createsuperuser
    )
    echo.
    
    echo Creating API token...
    python manage.py create_token "default"
    echo.
    echo Save the token above! You will need it for API calls.
    echo.
)

REM Start server
echo Starting development server...
echo.
echo Dashboard: http://localhost:8000
echo Admin: http://localhost:8000/admin
echo.
python manage.py runserver 0.0.0.0:8000

