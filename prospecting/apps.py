from django.apps import AppConfig


class ProspectingConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'prospecting'


    def ready(self):
        from django.conf import settings
        if settings.SEARCH_PROVIDER == "osm" and "example.com" in settings.HTTP_USER_AGENT:
            import logging
            logging.getLogger("prospecting").warning(
                "HTTP_USER_AGENT still uses example.com. OpenStreetMap may block searches (403). "
                "Set HTTP_USER_AGENT in .env to include your real email.")
