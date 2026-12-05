"""Account-owned interface language, shared by templates and frontend payloads."""
from django import forms
from django.conf import settings
from django.utils import translation
from django.utils.cache import patch_vary_headers
from django.utils.translation import gettext, gettext_lazy as _


INTERFACE_LANGUAGES = (('vi', 'Tiếng Việt'), ('en', 'English'))
LANGUAGE_CODES = frozenset(code for code, _ in INTERFACE_LANGUAGES)


def taxonomy_label(value):
    """Translate display labels without changing stored taxonomy/filter values."""
    label = str(value)
    translated = gettext(label)
    if translated != label:
        return translated
    return ' / '.join(gettext(part) for part in label.split(' / '))


class LanguagePreferenceForm(forms.Form):
    language = forms.ChoiceField(label=_('Ngôn ngữ'), choices=INTERFACE_LANGUAGES)


def set_language_cookie(response, language):
    response.set_cookie(
        settings.LANGUAGE_COOKIE_NAME, language,
        max_age=settings.LANGUAGE_COOKIE_AGE,
        path=settings.LANGUAGE_COOKIE_PATH,
        domain=settings.LANGUAGE_COOKIE_DOMAIN,
        secure=settings.LANGUAGE_COOKIE_SECURE,
        httponly=settings.LANGUAGE_COOKIE_HTTPONLY,
        samesite=settings.LANGUAGE_COOKIE_SAMESITE,
    )


class LanguagePreferenceMiddleware:
    """Resolve locale after authentication and restore thread state after requests."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        account_language = (
            user.interface_language
            if user.is_authenticated and user.is_active and not user.erased_at else None
        )
        cookie_language = request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME)
        language = account_language if account_language in LANGUAGE_CODES else cookie_language
        language = language if language in LANGUAGE_CODES else 'vi'
        with translation.override(language):
            request.LANGUAGE_CODE = language
            response = self.get_response(request)
            # A successful preference POST can change the current request's
            # language before adding its translated success message.
            current = request.LANGUAGE_CODE if request.LANGUAGE_CODE in LANGUAGE_CODES else language
            response.setdefault('Content-Language', current)
            patch_vary_headers(response, ('Cookie',))
            if (account_language in LANGUAGE_CODES and cookie_language != current
                    and settings.LANGUAGE_COOKIE_NAME not in response.cookies):
                set_language_cookie(response, current)
            return response
