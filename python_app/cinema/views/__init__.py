"""Public endpoint exports; implementations live in focused feature modules.

The explicit exports keep URL configuration and existing Python imports stable.
Shared access checks and queries are implemented outside the view layer.
"""

from ..access import can_watch, require_watch
from ..queries import catalog_movies, public_country_groups
from ..rooms.access import accessible_room
from .accounts import profile, profile_avatar, profile_language, register
from .catalog import catalog, landing
from .community import comment, delete_comment, rate, watchlist_toggle
from .dashboard import studio
from .discovery import actor_detail, actors, categories, countries, director_detail, directors
from .library import clear_history, hide_continue, library, remove_saved
from .membership import checkout, ipn, payment_return, plans
from .movies import movie_detail, movie_poster_click, movie_trailer, movie_trailer_data
from .playback import progress, report, stream, stream_ticket, watch
from .premieres import premiere, premiere_control, premiere_state_view, premieres
from .room_admission import join_room, room_admission
from .room_playback import room_selection, room_state
from .room_playlist import room_playlist
from .rooms import create_room, leave_room, room, room_player, rooms

__all__ = [
    'accessible_room', 'actor_detail', 'actors', 'can_watch', 'catalog', 'catalog_movies',
    'director_detail', 'directors', 'categories', 'checkout', 'clear_history', 'comment', 'countries', 'create_room',
    'delete_comment', 'hide_continue', 'ipn', 'join_room', 'landing', 'leave_room',
    'library', 'remove_saved', 'movie_detail', 'movie_poster_click', 'movie_trailer', 'movie_trailer_data', 'payment_return', 'plans', 'profile',
    'profile_avatar', 'profile_language', 'progress', 'public_country_groups', 'rate', 'register',
    'report', 'require_watch', 'room', 'room_admission', 'room_player', 'room_playlist',
    'room_selection', 'room_state', 'rooms', 'stream', 'stream_ticket', 'studio',
    'watch', 'watchlist_toggle', 'premieres', 'premiere', 'premiere_state_view', 'premiere_control',
]
