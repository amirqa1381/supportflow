# SupportFlow — Starter Repository

A starter scaffold for a multi-tenant customer support platform built with Django and Django REST Framework.

## Included

- Django project configuration
- Django REST Framework
- PostgreSQL configuration
- Docker Compose for the web service and PostgreSQL
- API schema and Swagger UI configuration
- Starter app packages: accounts, organizations, tickets, audit
- pytest configuration
- Environment variable template

## Intentionally not implemented

This repository does **not** contain business models, authentication flows, tenant isolation, role permissions, ticket workflows, Celery, Redis, or tests for business behavior. Build these with your mentor rather than treating generated code as finished.

## Local setup

1. Copy `.env.example` to `.env`.
2. Build and start the services:

   ```bash
   docker compose up --build
   ```

3. In another terminal, run migrations:

   ```bash
   docker compose exec web python manage.py migrate
   ```

4. Create an admin account:

   ```bash
   docker compose exec web python manage.py createsuperuser
   ```

5. Open:
   - API docs: http://127.0.0.1:8000/api/docs/
   - Django admin: http://127.0.0.1:8000/admin/

PostgreSQL is exposed on `127.0.0.1:5433` on the host to avoid colliding with a local PostgreSQL service.

## Development without Docker

Use Python 3.12+, create a virtual environment, install `requirements.txt`, copy `.env.example` to `.env`, and change `POSTGRES_HOST` to `127.0.0.1` if using a host PostgreSQL instance. Then run migrations and `python manage.py runserver`.

## Engineering rule

Do not start by adding every feature. First agree on requirements, tenancy strategy, data model, threat model, and acceptance criteria. Implement in small vertical slices with tests.
