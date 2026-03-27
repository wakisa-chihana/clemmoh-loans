# Docker & GitHub Actions Deployment Guide

## Quick Setup

### 1. **Local Development with Docker**

```bash
# Build the Docker image
docker build -t clemmoh-loans .

# Run with Docker Compose (Dev)
docker compose -f docker-compose.dev.yml up -d

# Access the app
# URL: http://localhost:8000
# Database: localhost:5432

# View logs
docker compose -f docker-compose.dev.yml logs -f app

# Stop containers
docker compose -f docker-compose.dev.yml down
```

### 2. **GitHub Actions Setup**

#### Add GitHub Secrets
Go to Repository Settings → Secrets and variables → Actions, add:

```
VPS_HOST           = 63.250.42.205  (your VPS IP)
VPS_USER           = root           (SSH user)
VPS_SSH_KEY        = (paste private SSH key contents)
VPS_SSH_PORT       = 22             (SSH port, default 22)
APP_DIR            = /home/app      (deployment directory on VPS)
```

**To generate SSH key:**
```bash
ssh-keygen -t ed25519 -f deploy_key -N ""
# Copy contents of deploy_key to VPS_SSH_KEY
# Add deploy_key.pub to ~/.ssh/authorized_keys on VPS
```

### 3. **VPS Preparation (Ubuntu/Debian)**

SSH into your VPS and run:

```bash
# Update system
sudo apt-get update && sudo apt-get upgrade -y

# Install Docker
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER

# Install Git
sudo apt-get install -y git

# Create app directory
mkdir -p /home/app
cd /home/app

# Clone repository
git clone <your-github-repo-url> .

# Copy .env file (or create new one)
cp .env.example .env
# Edit .env with production values
nano .env
```

### 4. **First-Time Manual Deployment**

```bash
# On your VPS
cd /home/app

# Build and start containers
docker compose -f docker-compose.prod.yml up -d

# Run migrations manually (first time)
docker compose -f docker-compose.prod.yml exec app \
  python manage.py migrate --noinput

# Create superuser (optional)
docker compose -f docker-compose.prod.yml exec app \
  python manage.py createsuperuser

# Check status
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs -f app
```

### 5. **Access the App**

- **HTTP**: `http://63.250.42.205:8000`
- **Admin**: `http://63.250.42.205:8000/admin`

---

## Deployment Flow

### Automatic (via GitHub Actions)

```
You push code to main branch
    ↓
GitHub Actions triggers
    ↓
1. Run tests + code quality checks
    ↓
2. Build Docker image
    ↓
3. Push to registry (GHCR)
    ↓
4. SSH into VPS & deploy
    ↓
5. Verify health endpoint
```

### Manual Troubleshooting

```bash
# SSH into VPS
ssh root@63.250.42.205

# Go to app directory
cd /home/app

# View logs
docker compose -f docker-compose.prod.yml logs app

# Restart app
docker compose -f docker-compose.prod.yml restart app

# Stop all
docker compose -f docker-compose.prod.yml down

# Clean up (remove old images)
docker system prune -a
```

---

## File Structure

```
.
├── Dockerfile                  # Production image
├── docker-compose.dev.yml      # Local development
├── docker-compose.prod.yml     # VPS deployment
├── entrypoint.sh              # Container startup script
├── .dockerignore              # Files to exclude from image
├── .github/workflows/
│   └── deploy.yml             # GitHub Actions workflow
└── requirements.txt           # Python dependencies (with gunicorn)
```

---

## Environment Variables (.env)

**Development** (local Docker):
```bash
DEBUG=True
DATABASE_HOST=db
DATABASE_NAME=clemmoh_loans
```

**Production** (VPS — PostgreSQL on the same server):
```bash
DEBUG=False
DATABASE_HOST=localhost
DATABASE_PORT=5432
DATABASE_NAME=clemmohloans_db
DATABASE_USER=clemmohloans
DATABASE_PASSWORD=your-password
SECRET_KEY=your-very-secret-key
DJANGO_ALLOWED_HOSTS=your-domain.com,63.250.42.205
```
> **Note**: The container runs with `--network=host` so it shares the VPS network stack.
> Use `DATABASE_HOST=localhost` (or `127.0.0.1`) to reach PostgreSQL running on the same VPS.
> If PostgreSQL is on a **separate** server, set `DATABASE_HOST` to that server's IP.

---

## Common Issues

### 1. Permission Denied (SSH)
```bash
# Fix SSH key permissions on VPS
chmod 600 ~/.ssh/authorized_keys
chmod 700 ~/.ssh
```

### 2. Database Connection Error
```bash
# If PostgreSQL is on the SAME VPS as the app:
#   Set DATABASE_HOST=localhost in your .env (not the VPS external IP).
#   The container uses --network=host, so localhost = the VPS itself.

# If PostgreSQL is on a DIFFERENT server:
#   Set DATABASE_HOST to that server's IP/hostname.

# Test PostgreSQL connectivity from the VPS (before starting container):
nc -z -w5 localhost 5432 && echo "PostgreSQL reachable" || echo "Connection refused"

# Check PostgreSQL is listening:
sudo systemctl status postgresql

# If connection is still refused, check PostgreSQL listen_addresses:
sudo grep listen_addresses /etc/postgresql/*/main/postgresql.conf
# Should include 'localhost' or '*'
```

### 3. Port Already in Use
```bash
# Kill process on port 8000
sudo lsof -ti:8000 | xargs kill -9
```

### 4. Django Not Found
```bash
# Rebuild image without cache
docker compose -f docker-compose.prod.yml up -d --build --no-cache
```

---

## Next Steps

1. ✅ Push code to GitHub (`git push origin main`)
2. ✅ Configure secrets in GitHub
3. ✅ Prepare VPS with Docker & Git
4. ✅ First manual deployment
5. ✅ GitHub Actions will handle all future pushes

---

## Health Check

Test if deployment is working:
```bash
curl -v http://63.250.42.205:8000/
```

You should get a response (not a timeout or connection refused).
