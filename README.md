# Tariff Code

This is the REST API backend with django for the Turkish custom tariff codes

[![Built with Cookiecutter Django](https://img.shields.io/badge/built%20with-Cookiecutter%20Django-ff69b4.svg?logo=cookiecutter)](https://github.com/cookiecutter/cookiecutter-django/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)

License: MIT

## Settings

Moved to [settings](https://cookiecutter-django.readthedocs.io/en/latest/1-getting-started/settings.html).

## Basic Commands

### Setting Up Your Users

- To create a **normal user account**, just go to Sign Up and fill out the form. Once you submit it, you'll see a "Verify Your E-mail Address" page. Go to your console to see a simulated email verification message. Copy the link into your browser. Now the user's email should be verified and ready to go.

- To create a **superuser account**, use this command:

      uv run python manage.py createsuperuser

For convenience, you can keep your normal user logged in on Chrome and your superuser logged in on Firefox (or similar), so that you can see how the site behaves for both kinds of users.

### Type checks

Running type checks with mypy:

    uv run mypy tariff_code

### Test coverage

To run the tests, check your test coverage, and generate an HTML coverage report:

    uv run coverage run -m pytest
    uv run coverage html
    uv run open htmlcov/index.html

#### Running tests with pytest

    uv run pytest

### Live reloading and Sass CSS compilation

Moved to [Live reloading and SASS compilation](https://cookiecutter-django.readthedocs.io/en/latest/2-local-development/developing-locally.html#using-webpack-or-gulp).

### Local stack

    docker compose -f docker-compose.local.yml up

This starts Django, PostgreSQL, Redis and a single-node Elasticsearch. Run the tests inside it:

    docker compose -f docker-compose.local.yml run --rm django pytest

Redis is only Django's cache. Celery settings are kept but dormant: no worker, beat or Flower runs. Local emails are printed to the console.

The API lives under `/api/v1/`. The OpenAPI schema (`/api/v1/openapi.json`) is public; the interactive docs (`/api/v1/docs`) require a staff login.

## Deployment

The following details how to deploy this application.

### Search index

The search index is built only when an edition is published, so a change to the analyzers or mappings in `apps/search/index.py` does not reach an index that already exists. After deploying such a change, publish the current edition again:

    python manage.py publish_edition <current year>

Run it for the current edition only, because publishing an edition also makes it the current one. An earlier edition gets a new index if it is ever published again.

### Docker

See detailed [cookiecutter-django Docker documentation](https://cookiecutter-django.readthedocs.io/en/latest/3-deployment/deployment-with-docker.html).
