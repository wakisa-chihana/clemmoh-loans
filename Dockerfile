# Pull official base image
FROM python:3.12-slim

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Set work directory
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

# Install gunicorn (WSGI server)
RUN pip install gunicorn

# Copy project files
COPY . .

# Download vendor JS files
RUN mkdir -p static/vendors/bootstrap \
             static/vendors/anchorjs \
             static/vendors/is \
             static/vendors/fontawesome \
             static/vendors/lodash \
             static/vendors/popper \
             static/vendors/list.js && \
    curl -so static/vendors/popper/popper.min.js https://cdn.jsdelivr.net/npm/@popperjs/core@2.11.8/dist/umd/popper.min.js && \
    curl -so static/vendors/bootstrap/bootstrap.min.js https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/js/bootstrap.min.js && \
    curl -so static/vendors/anchorjs/anchor.min.js https://cdn.jsdelivr.net/npm/anchor-js@4.3.1/anchor.min.js && \
    curl -so static/vendors/is/is.min.js https://cdnjs.cloudflare.com/ajax/libs/is_js/0.9.0/is.min.js && \
    curl -so static/vendors/fontawesome/all.min.js https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/js/all.min.js && \
    curl -so static/vendors/lodash/lodash.min.js https://cdn.jsdelivr.net/npm/lodash@4.17.21/lodash.min.js && \
    curl -so static/vendors/list.js/list.min.js https://cdnjs.cloudflare.com/ajax/libs/list.js/2.3.1/list.min.js

# Collect static files
RUN python manage.py collectstatic --noinput || true

# Expose port
EXPOSE 8000

# Start app with migrations and collectstatic
CMD sh -c "python manage.py migrate --noinput && python manage.py collectstatic --noinput && gunicorn clemmoh_loans.wsgi:application --bind 0.0.0.0:8000 --workers 2"