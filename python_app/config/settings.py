import json
import os
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
DEBUG = os.getenv('DEBUG', '1') == '1'
SECRET_KEY = os.getenv('DJANGO_SECRET_KEY', 'local-development-only-do-not-deploy-this-key')
if not DEBUG and (len(SECRET_KEY) < 50 or SECRET_KEY.startswith('local-')):
    raise ImproperlyConfigured('Production requires a unique DJANGO_SECRET_KEY of at least 50 characters.')
ALLOWED_HOSTS = os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1,[::1]').split(',')
CSRF_TRUSTED_ORIGINS = [s for s in os.getenv('CSRF_TRUSTED_ORIGINS', '').split(',') if s]
INSTALLED_APPS = ['cinema.admin_site.LumiereAdminConfig', 'django.contrib.auth', 'django.contrib.contenttypes', 'django.contrib.sessions', 'django.contrib.messages', 'django.contrib.staticfiles', 'cinema']
MIDDLEWARE = ['django.middleware.security.SecurityMiddleware', 'django.contrib.sessions.middleware.SessionMiddleware', 'django.middleware.common.CommonMiddleware', 'django.contrib.auth.middleware.AuthenticationMiddleware', 'cinema.language_preferences.LanguagePreferenceMiddleware', 'cinema.middleware.SecurityMiddleware', 'django.middleware.csrf.CsrfViewMiddleware', 'django.contrib.messages.middleware.MessageMiddleware', 'django.middleware.clickjacking.XFrameOptionsMiddleware']
ROOT_URLCONF = 'config.urls'
TEMPLATES = [{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'DIRS': [BASE_DIR / 'templates'], 'APP_DIRS': True, 'OPTIONS': {'context_processors': ['django.template.context_processors.request', 'django.contrib.auth.context_processors.auth', 'django.contrib.messages.context_processors.messages', 'django.template.context_processors.i18n']}}]
WSGI_APPLICATION = 'config.wsgi.application'
# Claim the SQLite write lock up front so simultaneous room requests can wait instead
# of failing when an atomic block upgrades from a member lookup to a write.
DATABASES = {'default': {
    'ENGINE': 'django.db.backends.sqlite3',
    'NAME': BASE_DIR / 'db.sqlite3',
    'OPTIONS': {'transaction_mode': 'IMMEDIATE'},
}}
if os.getenv('DB_NAME'):
    import pymysql
    pymysql.install_as_MySQLdb()
    DATABASES = {'default': {'ENGINE': 'django.db.backends.mysql', 'NAME': os.environ['DB_NAME'], 'USER': os.getenv('DB_USER', 'root'), 'PASSWORD': os.getenv('DB_PASSWORD', ''), 'HOST': os.getenv('DB_HOST', '127.0.0.1'), 'PORT': os.getenv('DB_PORT', '3306'), 'OPTIONS': {'charset': 'utf8mb4', 'init_command': "SET sql_mode='STRICT_TRANS_TABLES'"}}}
AUTH_USER_MODEL = 'cinema.User'
AUTH_PASSWORD_VALIDATORS = [{'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'}, {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'}, {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'}, {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'}]
LANGUAGE_CODE = 'vi'
LANGUAGES = [('vi', 'Tiếng Việt'), ('en', 'English')]
LOCALE_PATHS = [BASE_DIR / 'locale']
LANGUAGE_COOKIE_AGE = 60 * 60 * 24 * 365
LANGUAGE_COOKIE_HTTPONLY = True
LANGUAGE_COOKIE_SAMESITE = 'Lax'
LANGUAGE_COOKIE_SECURE = not DEBUG
TIME_ZONE = 'Asia/Ho_Chi_Minh'
USE_I18N = True
USE_TZ = True
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_ROOT = BASE_DIR / 'public_media'
MEDIA_URL = '/media/'
PRIVATE_MEDIA_ROOT = Path(os.getenv('PRIVATE_MEDIA_ROOT', str(BASE_DIR / 'private_media')))
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
LOGIN_URL = '/accounts/login/'
LOGIN_REDIRECT_URL = '/browse/'
LOGOUT_REDIRECT_URL = '/'
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = 31536000 if not DEBUG else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'
FILE_UPLOAD_MAX_MEMORY_SIZE = 0
DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 200
MAX_VIDEO_BYTES = int(os.getenv('MAX_VIDEO_BYTES', str(4 * 1024**3)))
STREAM_TOKEN_AGE = 600
# Playback sessions older than this are removed by the video worker (and prune_playback_sessions).
PLAYBACK_SESSION_RETENTION_DAYS = int(os.getenv('PLAYBACK_SESSION_RETENTION_DAYS', '180'))
# Studio warns when free space on the private media disk falls below these limits.
STORAGE_WARNING_FREE_PERCENT = float(os.getenv('STORAGE_WARNING_FREE_PERCENT', '15'))
STORAGE_CRITICAL_FREE_PERCENT = float(os.getenv('STORAGE_CRITICAL_FREE_PERCENT', '5'))
# The public IMDb dataset is for personal/non-commercial use. Production must
# explicitly enable it when that use fits the deployed service.
IMDB_SYNC_ENABLED = os.getenv('IMDB_SYNC_ENABLED', '1' if DEBUG else '0') == '1'
IMDB_DATA_ROOT = Path(os.getenv('IMDB_DATA_ROOT', str(BASE_DIR / '.imdb-cache')))
IMDB_SYNC_INTERVAL = int(os.getenv('IMDB_SYNC_INTERVAL', '60'))
EMAIL_BACKEND = os.getenv('EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend' if DEBUG else 'django.core.mail.backends.smtp.EmailBackend')
EMAIL_HOST = os.getenv('EMAIL_HOST', '')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '587'))
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_TLS = True
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'Lumiere <noreply@localhost>')
PRIVACY_CONTACT_EMAIL = os.getenv('PRIVACY_CONTACT_EMAIL', '').strip()
REDIS_URL = os.getenv('REDIS_URL')
if not DEBUG and not REDIS_URL:
    raise ImproperlyConfigured('Production requires REDIS_URL for shared rate limits.')
CACHES = {'default': {'BACKEND': 'django_redis.cache.RedisCache', 'LOCATION': REDIS_URL, 'OPTIONS': {'CLIENT_CLASS': 'django_redis.client.DefaultClient'}}} if REDIS_URL else {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
WAF_MODE = os.getenv('WAF_MODE', 'monitor').strip().lower()
if WAF_MODE not in ('off', 'monitor', 'enforce'):
    raise ImproperlyConfigured('WAF_MODE must be off, monitor, or enforce.')
WAF_BEHAVIOR_MITIGATION = os.getenv('WAF_BEHAVIOR_MITIGATION', '1') == '1'
VNPAY_TMN_CODE = os.getenv('VNPAY_TMN_CODE', '')
VNPAY_HASH_SECRET = os.getenv('VNPAY_HASH_SECRET', '')
VNPAY_URL = os.getenv('VNPAY_URL', 'https://sandbox.vnpayment.vn/paymentv2/vpcpay.html')
PUBLIC_ORIGIN = os.getenv('PUBLIC_ORIGIN', 'http://127.0.0.1:8000').rstrip('/')
try:
    ROOM_VOICE_ICE_SERVERS = json.loads(os.getenv('ROOM_VOICE_ICE_SERVERS') or '[]')
except ValueError as exc:
    raise ImproperlyConfigured('ROOM_VOICE_ICE_SERVERS must be a JSON array of RTCIceServer entries.') from exc
if not isinstance(ROOM_VOICE_ICE_SERVERS, list):
    raise ImproperlyConfigured('ROOM_VOICE_ICE_SERVERS must be a JSON array of RTCIceServer entries.')

PASSWORD_HASHERS = ['django.contrib.auth.hashers.PBKDF2PasswordHasher', 'django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher', 'django.contrib.auth.hashers.BCryptSHA256PasswordHasher', 'cinema.hashers.LaravelBCryptPasswordHasher']

if os.getenv('TRUST_PROXY', '0') == '1':
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

FILE_UPLOAD_HANDLERS = ['cinema.uploads.BoundedUploadHandler', 'django.core.files.uploadhandler.TemporaryFileUploadHandler']

AUTHENTICATION_BACKENDS = ['cinema.backends.EmailOrUsernameBackend']
TRUST_PROXY = os.getenv('TRUST_PROXY', '0') == '1'
TRUSTED_PROXY_IPS = os.getenv('TRUSTED_PROXY_IPS', '127.0.0.1,::1').split(',')

# Optional local speech service. Original movie files never leave this host.
SPEECH_API_URL = os.getenv('SPEECH_API_URL', '').rstrip('/')
SPEECH_API_TOKEN = os.getenv('SPEECH_API_TOKEN', '')
SPEECH_MODEL_VERSION = os.getenv('SPEECH_MODEL_VERSION', 'faster-whisper-tiny-v1')
SPEECH_TIMEOUT = int(os.getenv('SPEECH_TIMEOUT', '1800'))

# Empty by default: subtitle text is never sent to an unconfigured service.
TRANSLATION_API_URL = os.getenv('TRANSLATION_API_URL', '')
TRANSLATION_API_KEY = os.getenv('TRANSLATION_API_KEY', '')
TRANSLATION_PROVIDER_VERSION = os.getenv('TRANSLATION_PROVIDER_VERSION', 'libretranslate-v1')
TRANSLATION_TARGETS = tuple(value.strip().lower() for value in os.getenv('TRANSLATION_TARGETS', 'vi,en').split(',') if value.strip())
TRANSLATION_TIMEOUT = 60
