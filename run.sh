#!/bin/bash
# Quick start script for Linux/Mac
# Usage: ./run.sh

set -e

echo "========================================"
echo "  Chat Dashboard - Quick Start"
echo "========================================"
echo ""

# Check if venv exists
if [ ! -d "venv" ]; then
    echo "Creating virtual environment..."
    python3 -m venv venv
    echo ""
fi

# Activate venv
echo "Activating virtual environment..."
source venv/bin/activate
echo ""

# Check if requirements installed
if ! python -c "import django" 2>/dev/null; then
    echo "Installing dependencies..."
    pip install -r requirements.txt
    echo ""
fi

# Check if .env exists
if [ ! -f ".env" ]; then
    echo "Creating .env file..."
    cp .env.example .env
    echo ""
    echo "⚠️  Please edit .env file with your configuration!"
    echo "Press Enter to continue..."
    read
fi

# Run migrations if needed
if [ ! -f "db.sqlite3" ]; then
    echo "Running migrations..."
    python manage.py migrate
    echo ""
    
    echo ""
    echo "Do you want to create a superuser? (y/n)"
    read -r create_user
    if [ "$create_user" = "y" ] || [ "$create_user" = "Y" ]; then
        python manage.py createsuperuser
    fi
    echo ""
    
    echo "Creating API token..."
    python manage.py create_token "default"
    echo ""
    echo "⚠️  Save the token above! You will need it for API calls."
    echo ""
fi

# Start server
echo "Starting development server..."
echo ""
echo "Dashboard: http://localhost:8000"
echo "Admin: http://localhost:8000/admin"
echo ""
python manage.py runserver 0.0.0.0:8000

