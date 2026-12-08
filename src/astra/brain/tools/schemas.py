"""
Pydantic v2 Tool Schemas and OpenAI Function Definitions for Astra 2.0.

Provides strongly-typed parameter validation and canonical JSON schema generation
for computer control and desktop automation tools.
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class FileReadInput(BaseModel):
    """Parameters for reading file contents safely."""
    path: str = Field(description="Absolute path to file to read")
    start_line: Optional[int] = Field(default=1, description="1-based starting line number")
    end_line: Optional[int] = Field(default=None, description="1-based ending line number")


class FileWriteInput(BaseModel):
    """Parameters for creating or modifying files in scoped workspaces."""
    path: str = Field(description="Absolute destination file path")
    content: str = Field(description="Full text content to write")
    mode: Literal["overwrite", "append"] = Field(default="overwrite", description="Write mode: overwrite or append")


class FileDeleteInput(BaseModel):
    """Parameters for permanently deleting files (Tier 2 sensitive)."""
    path: str = Field(description="Target file path to permanently delete")
    backup_first: bool = Field(default=True, description="Create recovery backup before unlinking")


class FileSearchInput(BaseModel):
    """Parameters for finding files by name, glob pattern, or extension across safe user directories."""
    query: str = Field(description="Search query or glob pattern (e.g. 'invoice', '*.pdf', 'report')")
    search_path: Optional[str] = Field(
        default=None, description="Optional root directory to search within (defaults to safe user documents/downloads/desktop/workspace)"
    )
    extension: Optional[str] = Field(
        default=None, description="Optional extension filter (e.g. 'pdf', 'docx', 'md', 'txt')"
    )
    search_content: Optional[bool] = Field(
        default=False, description="Whether to search inside the text content of files rather than just filenames (safe grep)"
    )
    max_results: int = Field(default=20, ge=1, le=50, description="Maximum number of files to return")


class DocumentReadInput(BaseModel):
    """Parameters for extracting text from documents (PDF, DOCX, Markdown, plain text, code)."""
    path: str = Field(description="Path to the document file (PDF, DOCX, MD, TXT, etc.)")
    max_chars: int = Field(default=15000, ge=500, le=50000, description="Maximum characters of text to extract")
    page_limit: Optional[int] = Field(default=None, ge=1, description="Optional page limit for PDF documents")


class FileMetadataInput(BaseModel):
    """Parameters for inspecting file size, timestamps, permissions, and document attributes."""
    path: str = Field(description="Path to the file to inspect")


class HyprlandWindowInput(BaseModel):
    """Parameters for managing Wayland windows, workspaces, and compositor state in Hyprland."""
    action: Literal[
        "focus",
        "close",
        "toggle_float",
        "fullscreen",
        "pin",
        "switch_workspace",
        "move_to_workspace",
        "list_windows",
        "get_active_window",
        "list_workspaces",
    ] = Field(
        description="Action to perform: 'focus' a window, 'close' window, 'toggle_float', 'fullscreen', 'pin', 'switch_workspace', 'move_to_workspace', 'list_windows', 'get_active_window', or 'list_workspaces'"
    )
    target: Optional[str] = Field(
        default=None, description="Window class, title, hex address, or workspace target"
    )
    workspace: Optional[str] = Field(
        default=None, description="Workspace number or name (e.g. '1', '2', 'special')"
    )
    coordinates: Optional[Dict[str, int]] = Field(
        default=None, description="Target coordinates (x, y) if moving window"
    )


class SystemControlInput(BaseModel):
    """Parameters for Linux system audio volume, brightness, hardware stats, notifications, and MPRIS media playback."""
    subsystem: Literal["volume", "brightness", "system_stats", "notification", "media"] = Field(
        description="Target Linux desktop subsystem: 'volume' (wpctl), 'brightness' (brightnessctl), 'system_stats' (CPU/RAM/battery), 'notification' (notify-send), or 'media' (MPRIS playback)"
    )
    action: Literal[
        "get", "set", "raise", "lower", "mute", "unmute", "toggle_mute",
        "play", "pause", "toggle", "play_pause", "stop", "next", "previous", "status", "list_players", "volume"
    ] = Field(
        description="Action to perform: 'get' (status/value), 'set' (volume/brightness), 'raise', 'lower', 'mute', 'play', 'pause', 'toggle', 'stop', 'next', 'previous', 'status', 'list_players'",
    )
    value: Optional[str] = Field(
        default=None, description="Value or parameter: e.g. '50%', '75%', delta '+10%', or notification text"
    )
    title: Optional[str] = Field(
        default=None, description="Optional notification title"
    )
    player: Optional[str] = Field(
        default=None, description="Optional target media player name: e.g. 'spotify', 'zen', 'firefox', 'vlc', 'mpv'"
    )


class TerminalExecuteInput(BaseModel):
    """Parameters for executing audited shell commands (Tier 2 sensitive)."""
    command: str = Field(description="Shell command line string to execute")
    working_directory: Optional[str] = Field(
        default=None, description="Target directory context for execution (defaults to current working directory or home)"
    )
    timeout_seconds: float = Field(
        default=30.0, ge=1.0, le=300.0, description="Max execution time in seconds"
    )


class AppLaunchInput(BaseModel):
    """Parameters for launching desktop applications, opening URLs or running common user desktop apps."""
    app_name: str = Field(description="Name or command of the application to launch (e.g. 'antigravity', 'spotify', 'zen-browser', 'kitty', 'code', 'discord')")
    args: Optional[str] = Field(default=None, description="Optional command-line arguments, URL, or file path to pass")


class GitControlInput(BaseModel):
    """Parameters for local and remote Git repository management."""
    repo_path: str = Field(description="Local path to the git repository root")
    action: Literal["status", "diff", "add", "commit", "push"] = Field(
        description="Git action to perform"
    )
    message: Optional[str] = Field(default=None, description="Commit message if committing")
    remote: Optional[str] = Field(default="origin", description="Remote name for git push")
    branch: Optional[str] = Field(default=None, description="Target branch name")


class MemoryManageInput(BaseModel):
    """Parameters for remembering, recalling, updating, deleting, or searching persistent user memories, preferences, and personal notes."""
    action: Literal[
        "remember",
        "recall",
        "update",
        "delete",
        "forget",
        "save_note",
        "search_notes",
        "list_notes",
        "clear_working",
    ] = Field(
        description="Memory action to perform: 'remember' (save a fact), 'recall' (search memories), 'update' (modify memory), 'delete' (remove specific fact), 'forget' (topic removal), 'save_note' (store personal note), 'search_notes' (search notes), 'list_notes' (view notes), 'clear_working' (reset session context)"
    )
    key: Optional[str] = Field(
        default=None,
        description="The subject or attribute name of the fact / title of the note (e.g. 'favorite_music', 'project_setup', 'wifi_password', 'meeting_notes')"
    )
    content: Optional[str] = Field(
        default=None,
        description="The fact details, note content, or search query to store or recall"
    )
    category: Literal["profile", "working", "project", "long_term", "notes"] = Field(
        default="long_term",
        description="Memory tier: 'profile' (user preferences & identity), 'long_term' (permanent knowledge & habits), 'notes' (personal notes & memos), 'project' (work/code notes), or 'working' (temporary session context)"
    )


class ScreenInspectInput(BaseModel):
    """Parameters for capturing and reading the contents of the user's screen or active window."""
    action: Literal["inspect_screen", "get_active_window", "read_recent_ocr"] = Field(
        default="inspect_screen",
        description="Action to perform: 'inspect_screen' to capture & OCR the current display, 'get_active_window' for window title, or 'read_recent_ocr' for cached screen text",
    )


class ScreenControlInput(BaseModel):
    """Parameters for real screen control: moving the pointer, clicking, scrolling, dragging, typing text, and sending keyboard shortcuts on the user's desktop."""
    action: Literal[
        "move_cursor",
        "move_cursor_relative",
        "get_cursor",
        "click",
        "scroll",
        "drag",
        "type_text",
        "key",
    ] = Field(
        description="Screen action to perform: 'move_cursor' (absolute move), 'move_cursor_relative' (relative move), 'get_cursor' (read position), 'click' (mouse click, optional x/y), 'scroll' (mouse wheel), 'drag' (press, move, release), 'type_text' (type into the focused window), or 'key' (keyboard shortcut like ctrl+l)"
    )
    x: Optional[int] = Field(default=None, description="Absolute screen X coordinate in pixels")
    y: Optional[int] = Field(default=None, description="Absolute screen Y coordinate in pixels")
    dx: Optional[int] = Field(default=None, description="Relative horizontal pointer movement in pixels")
    dy: Optional[int] = Field(default=None, description="Relative vertical pointer movement in pixels")
    to_x: Optional[int] = Field(default=None, description="Drag destination X coordinate in pixels")
    to_y: Optional[int] = Field(default=None, description="Drag destination Y coordinate in pixels")
    button: Optional[Literal["left", "right", "middle"]] = Field(
        default="left", description="Mouse button for click or drag"
    )
    double: Optional[bool] = Field(default=False, description="Double-click instead of a single click")
    direction: Optional[Literal["up", "down", "left", "right"]] = Field(
        default="down", description="Scroll direction"
    )
    amount: Optional[int] = Field(default=3, description="Scroll steps or key repeat count")
    text: Optional[str] = Field(default=None, description="Exact text to type into the focused window")
    keys: Optional[str] = Field(
        default=None, description="Keyboard shortcut, e.g. 'ctrl+l', 'super+Return', 'ctrl+shift+t'"
    )
    repeat: Optional[int] = Field(default=1, description="How many times to send the keyboard shortcut")
    delay_ms: Optional[int] = Field(
        default=8, description="Delay in milliseconds between typed characters"
    )


class NixiControlInput(BaseModel):
    """Parameters for Astra's desktop productivity suite: to-do lists, timers, reminders, water tracking, and keep-awake."""
    action: Literal[
        "add_todo",
        "list_todos",
        "complete_todo",
        "delete_todo",
        "log_water",
        "get_water",
        "set_timer",
        "set_reminder",
        "list_timers",
        "cancel_timer",
        "set_caffeine",
        "get_status",
    ] = Field(description="Productivity action to perform")
    title: Optional[str] = Field(
        default=None, description="To-do title, reminder text, or timer label (e.g. 'buy milk', 'take a break')"
    )
    minutes: Optional[float] = Field(default=None, description="Duration in minutes for set_timer/set_reminder")
    seconds: Optional[float] = Field(default=None, description="Duration in seconds for set_timer/set_reminder")
    query: Optional[str] = Field(
        default=None, description="Substring used to locate a to-do (complete_todo/delete_todo) or timer/reminder (cancel_timer)"
    )
    enable: Optional[bool] = Field(default=None, description="For set_caffeine: True to keep the PC awake, False to disable")


class PhoneControlInput(BaseModel):
    """MANDATORY REAL-WORLD PHONE INTEGRATION TOOL:
    Controls and queries the user's connected Android phone.
    Astra has NO INTERNAL KNOWLEDGE of phone state, SMS messages, contacts, battery, or phone calls.
    YOU MUST INVOKE THIS TOOL whenever the user asks about:
    - Checking, listing, or reading SMS messages/texts (action='list_messages')
    - Reading a specific SMS conversation thread (action='read_conversation')
    - Phone battery, connection, or status (action='get_status')
    - Ringing the phone to locate it (action='ring_phone')
    - Sending an SMS text message (action='send_sms')
    - Searching or finding a contact (action='find_contact')
    - Making/initiating a phone call (action='initiate_call')
    CRITICAL: NEVER hallucinate, simulate, fake, or invent SMS messages, caller info, or contacts. If no messages exist or the tool returns empty, state that truthfully.
    """
    action: Literal[
        "get_status",
        "list_messages",
        "read_conversation",
        "send_sms",
        "find_contact",
        "ring_phone",
        "initiate_call",
        "mute_ringing",
    ] = Field(
        description="The phone action to execute: "
        "'list_messages' (MANDATORY when asked to check, read, or see SMS/texts - NEVER answer with fake texts), "
        "'get_status' (check battery and connection), "
        "'ring_phone' (make phone ring to find it), "
        "'send_sms' (send SMS message, requires recipient and message), "
        "'find_contact' (search phonebook contacts), "
        "'initiate_call' (place the call hands-free through the phone SIM; falls back to opening the dialer and reports that the call was not placed), "
        "'read_conversation' (read thread with a specific contact), "
        "'mute_ringing' (silence phone ringer)"
    )
    recipient: Optional[str] = Field(
        default=None, description="Contact name or phone number for SMS or calling"
    )
    message: Optional[str] = Field(
        default=None, description="Message text content when sending an SMS"
    )
    limit: Optional[int] = Field(
        default=5, description="Max messages or contacts to retrieve"
    )


class CalendarControlInput(BaseModel):
    """MANDATORY GOOGLE CALENDAR & SCHEDULE INTEGRATION TOOL:
    Queries and manages the user's real Google Calendar, upcoming meetings, events, and daily agenda.
    Astra has NO INTERNAL KNOWLEDGE of Kartik's calendar events, schedule, or appointments.
    YOU MUST INVOKE THIS TOOL whenever Kartik asks about:
    - His schedule, calendar, meetings, or agenda for today, tomorrow, this week, etc. (action='get_today_schedule' or action='list_events')
    - Creating, scheduling, or adding an event/meeting/appointment (action='create_event')
    - Rescheduling or modifying an existing event (action='update_event')
    - Canceling or deleting an event (action='delete_event')
    - Checking if Google Calendar is connected (action='get_status')
    CRITICAL: NEVER hallucinate, invent, or assume events or meetings. Always query this tool and report the real response.
    """
    action: Literal[
        "get_today_schedule",
        "list_events",
        "create_event",
        "update_event",
        "delete_event",
        "get_status",
    ] = Field(
        description="The calendar action to execute: "
        "'get_today_schedule' (today's schedule/agenda), "
        "'list_events' (list events by date_range like 'tomorrow', 'this week', 'next week'), "
        "'create_event' (schedule new meeting/event), "
        "'update_event' (change event time/title), "
        "'delete_event' (cancel/remove event), "
        "'get_status' (check connection status)"
    )
    summary: Optional[str] = Field(
        default=None, description="Event title / subject (e.g. 'Team Standup', 'Doctor Appointment')"
    )
    start_time: Optional[str] = Field(
        default=None, description="Start date/time in natural language (e.g. 'tomorrow at 3 PM', 'today at 5 PM', '2026-11-30T10:00:00')"
    )
    end_time: Optional[str] = Field(
        default=None, description="End date/time in natural language or ISO format (e.g. '4 PM')"
    )
    duration_minutes: Optional[int] = Field(
        default=60, description="Duration of event in minutes if end_time not provided (default 60)"
    )
    event_id: Optional[str] = Field(
        default=None, description="Specific Google Calendar event ID for update or deletion"
    )
    new_summary: Optional[str] = Field(
        default=None, description="New title when updating an event"
    )
    new_start_time: Optional[str] = Field(
        default=None, description="New start time when rescheduling an event"
    )
    new_end_time: Optional[str] = Field(
        default=None, description="New end time when rescheduling an event"
    )
    description: Optional[str] = Field(
        default=None, description="Optional description/notes for the event"
    )
    location: Optional[str] = Field(
        default=None, description="Optional location or video call link"
    )
    date_range: Optional[str] = Field(
        default=None, description="Natural date range for list_events (e.g. 'tomorrow', 'this week', 'next week', 'weekend')"
    )
    limit: Optional[int] = Field(
        default=10, description="Maximum number of events to return"
    )


class GmailControlInput(BaseModel):
    """
    Control Google Gmail on user's authorized account for:
    - Checking unread emails (action='list_unread')
    - Listing recent emails or searching emails by sender/topic (action='list_recent' or 'search_emails')
    - Reading the full body of an email (action='read_email')
    - Sending an email (action='send_email')
    - Checking Gmail connection status (action='get_status')
    CRITICAL: NEVER hallucinate or invent emails. Always query this tool and report real email contents truthfully.
    """
    action: Literal[
        "list_unread",
        "list_recent",
        "search_emails",
        "read_email",
        "send_email",
        "get_status",
    ] = Field(
        description="The Gmail action to execute: "
        "'list_unread' (get unread emails), "
        "'list_recent' (get latest emails), "
        "'search_emails' (search by query), "
        "'read_email' (read email content by query or message_id), "
        "'send_email' (send an email), "
        "'get_status' (check connection status)"
    )
    query: Optional[str] = Field(
        default=None, description="Search query or sender/subject filter (e.g. 'from:google', 'invoice', 'github')"
    )
    message_id: Optional[str] = Field(
        default=None, description="Specific Gmail message ID to read"
    )
    to: Optional[str] = Field(
        default=None, description="Recipient email address for sending email"
    )
    subject: Optional[str] = Field(
        default=None, description="Subject line of email for sending"
    )
    body: Optional[str] = Field(
        default=None, description="Body text content of email for sending"
    )
    limit: Optional[int] = Field(
        default=5, description="Maximum number of emails to retrieve (default 5)"
    )


class NotificationControlInput(BaseModel):
    action: Literal["send", "list", "mark_read", "clear", "status", "set_quiet_hours"] = Field(
        default="send",
        description=(
            "Notification action to execute: "
            "'send' (dispatch desktop or mobile notification), "
            "'list' (view recent notifications history), "
            "'mark_read' (mark notification as read), "
            "'clear' (clear notification history), "
            "'status' (view quiet hours and notification state), "
            "'set_quiet_hours' (configure quiet hours schedule)"
        ),
    )
    title: Optional[str] = Field(default=None, description="Notification title")
    body: Optional[str] = Field(default=None, description="Notification message body / details")
    priority: Optional[Literal["low", "normal", "high", "critical"]] = Field(
        default="normal", description="Urgency: 'low', 'normal', 'high', or 'critical'"
    )
    target: Optional[Literal["desktop", "android", "both"]] = Field(
        default="desktop", description="Destination: 'desktop' (Wayland desktop), 'android' (paired phone), or 'both'"
    )
    category: Optional[str] = Field(default="general", description="Category tag (e.g. 'general', 'alert', 'reminder')")
    notification_id: Optional[str] = Field(default=None, description="Notification ID to mark as read")
    limit: Optional[int] = Field(default=10, description="Max notifications to retrieve when listing history")
    unread_only: Optional[bool] = Field(default=False, description="Filter history to only unread notifications")
    enabled: Optional[bool] = Field(default=None, description="Enable or disable quiet hours (boolean)")
    start_time: Optional[str] = Field(default=None, description="Quiet hours start time in HH:MM (e.g. '22:00')")
    end_time: Optional[str] = Field(default=None, description="Quiet hours end time in HH:MM (e.g. '07:00')")
    announce_voice: Optional[bool] = Field(default=False, description="Whether to announce alert aloud via voice")
    force_delivery: Optional[bool] = Field(default=False, description="Bypass quiet hours delivery silencing")


class BriefingControlInput(BaseModel):
    action: Literal["generate", "schedule", "status", "cancel"] = Field(
        default="generate",
        description=(
            "Briefing action to execute: "
            "'generate' (compile today's morning/daily briefing covering calendar, emails, to-dos, alerts, and system state), "
            "'schedule' (configure recurring daily briefing time), "
            "'status' (view briefing schedule and status), "
            "'cancel' (disable scheduled daily briefing)"
        ),
    )
    format: Optional[Literal["markdown", "spoken", "json"]] = Field(
        default="markdown",
        description="Output format: 'markdown' (formatted text for screen), 'spoken' (conversational text for voice), or 'json'",
    )
    schedule_time: Optional[str] = Field(
        default=None,
        description="Target time for scheduled daily briefing in HH:MM format (e.g. '08:30')",
    )
    announce: Optional[bool] = Field(
        default=False,
        description="Whether to speak the generated briefing aloud via text-to-speech",
    )
    auto_announce: Optional[bool] = Field(
        default=False,
        description="Whether to speak aloud when triggered automatically by the scheduler",
    )


class WebResearchInput(BaseModel):
    action: Literal["research", "search", "read_page"] = Field(
        default="research",
        description=(
            "Web research action to execute: "
            "'research' (deep multi-source investigation with citations and synthesis), "
            "'search' (quick search returning ranked titles, snippets, and verified URLs), "
            "'read_page' (fetch and extract clean readable text from a specific URL)"
        ),
    )
    query: Optional[str] = Field(
        default=None,
        description="Search or research topic query (e.g. 'latest CachyOS features', 'Python 3.14 changes')",
    )
    url: Optional[str] = Field(
        default=None,
        description="Specific URL to retrieve and read (required for 'read_page')",
    )
    max_sources: Optional[int] = Field(
        default=3,
        description="Maximum distinct sources to read and compare (default 3)",
    )
    limit: Optional[int] = Field(
        default=5,
        description="Maximum search results to return (default 5)",
    )
    save_to_memory: Optional[bool] = Field(
        default=False,
        description="Whether to save the compiled research report to persistent personal memory notes",
    )


class SpotifyControlInput(BaseModel):
    """Controls the user's real Spotify account: play a named song, pause/resume,
    skip tracks, like the current song, queue a song, and report what is playing.
    Use action='play' with the song title (and artist when known) whenever the user
    names a track, e.g. 'play Falling Apart by Karan Aujla'.
    ALWAYS put the song title in `query` and the artist in `artist`; never put a
    song title inside `action`. Example for 'play Falling Apart by Karan Aujla':
    {"action": "play", "query": "Falling Apart", "artist": "Karan Aujla"}."""
    action: Literal[
        "play",
        "pause",
        "resume",
        "next",
        "previous",
        "stop",
        "like",
        "queue",
        "current",
        "search",
        "status",
    ] = Field(
        default="play",
        description=(
            "Spotify action: 'play' (search and start a named song), 'pause', "
            "'resume', 'next', 'previous', 'stop', 'like' (current track), "
            "'queue' (add a song or the current one to the queue), 'current' "
            "(what is playing), 'search' (find tracks), or 'status'."
        ),
    )
    query: Optional[str] = Field(
        default=None, description="Song title to play/search/queue (e.g. 'Falling Apart')"
    )
    artist: Optional[str] = Field(
        default=None, description="Artist name to narrow the Spotify search (e.g. 'Karan Aujla')"
    )
    device: Optional[str] = Field(
        default=None, description="Optional Spotify device name to play on (defaults to the active device)"
    )


class IdeControlInput(BaseModel):
    """Local IDE & project agent: discovers projects on this PC, opens any project
    in the user's chosen IDE (VS Code, code-oss, Codium, Cursor, Zed, Micro, Vim,
    Neovim, IntelliJ, PyCharm, WebStorm), opens files at a line, and runs
    build/test/lint commands inside the project directory."""
    action: Literal["list_projects", "open_project", "open_file", "run_command"] = Field(
        default="list_projects",
        description="IDE action: 'list_projects', 'open_project', 'open_file', or 'run_command'",
    )
    project: Optional[str] = Field(
        default=None, description="Project name or directory (e.g. 'Astra', 'my-api')"
    )
    path: Optional[str] = Field(
        default=None, description="Explicit project/file path, or working directory for a command"
    )
    ide: Optional[str] = Field(
        default=None,
        description="Target IDE/editor: 'code', 'vscode', 'code-oss', 'codium', 'cursor', 'zed', 'micro', 'vim', 'nvim', 'intellij', 'pycharm', 'webstorm', 'default'",
    )
    line: Optional[int] = Field(default=None, description="Line number to jump to when opening a file")
    command: Optional[str] = Field(
        default=None, description="Command to run inside the project (e.g. 'pytest -q', 'npm test', 'uv run ruff check')"
    )
    working_directory: Optional[str] = Field(
        default=None, description="Optional working directory for run_command"
    )
    timeout_seconds: Optional[float] = Field(
        default=60.0, description="Maximum command runtime in seconds"
    )


TOOL_INPUT_MODELS: Dict[str, type[BaseModel]] = {
    "app_launch": AppLaunchInput,
    "filesystem_read": FileReadInput,
    "filesystem_write": FileWriteInput,
    "filesystem_delete": FileDeleteInput,
    "file_search": FileSearchInput,
    "document_read": DocumentReadInput,
    "file_metadata": FileMetadataInput,
    "hyprland_control": HyprlandWindowInput,
    "linux_media_control": SystemControlInput,
    "terminal_execute": TerminalExecuteInput,
    "git_control": GitControlInput,
    "memory_manage": MemoryManageInput,
    "screen_inspect": ScreenInspectInput,
    "screen_control": ScreenControlInput,
    "nixi_control": NixiControlInput,
    "phone_control": PhoneControlInput,
    "calendar_control": CalendarControlInput,
    "gmail_control": GmailControlInput,
    "notification_control": NotificationControlInput,
    "briefing_control": BriefingControlInput,
    "web_research": WebResearchInput,
    "spotify_control": SpotifyControlInput,
    "ide_control": IdeControlInput,
}

TOOL_SECURITY_TIERS: Dict[str, int] = {
    "app_launch": 0,
    "filesystem_read": 0,
    "filesystem_write": 1,
    "filesystem_delete": 2,
    "file_search": 0,
    "document_read": 0,
    "file_metadata": 0,
    "hyprland_control": 0,
    "linux_media_control": 0,
    "terminal_execute": 2,
    "git_control": 1,  # push action escalated to Tier 2 in gateway
    "memory_manage": 0,
    "screen_inspect": 0,
    "screen_control": 2,  # Real mouse/keyboard injection requires Tier 2 policy
    "nixi_control": 0,
    "phone_control": 0,  # send_sms & initiate_call escalated to Tier 2
    "calendar_control": 0,  # create/update is Tier 1, delete is Tier 2
    "gmail_control": 0,  # send_email is Tier 2
    "notification_control": 0,
    "briefing_control": 0,
    "web_research": 0,
    "spotify_control": 0,
    "ide_control": 0,  # run_command escalates to Tier 2 in gateway (terminal policy)
}


def get_tool_security_tier(tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> int:
    """Returns the non-negotiable security tier for a tool invocation."""
    base_tier = TOOL_SECURITY_TIERS.get(tool_name, 2)
    # Dynamic escalation: git_control with action='push' escalates to Tier 2
    if tool_name == "git_control" and arguments:
        if arguments.get("action") == "push":
            return 2
    # Dynamic escalation: phone_control send_sms / initiate_call escalates to Tier 2 (Strict Human Approval)
    if tool_name == "phone_control" and arguments:
        action = arguments.get("action", "")
        if action in ("send_sms", "initiate_call"):
            return 2
        return 0
    # Dynamic escalation: calendar_control
    if tool_name == "calendar_control" and arguments:
        action = arguments.get("action", "")
        if action == "delete_event":
            return 2
        if action in ("create_event", "update_event"):
            return 1
        return 0
    # Dynamic escalation: ide_control run_command executes shell commands
    if tool_name == "ide_control" and arguments:
        if arguments.get("action") == "run_command":
            return 2
        return 0
    # Dynamic escalation: gmail_control
    if tool_name == "gmail_control" and arguments:
        action = arguments.get("action", "")
        if action == "send_email":
            return 2
        return 0
    return base_tier


def get_openai_tool_definitions(tool_names: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Generates standard OpenAI-compatible function calling schemas, optionally filtered by tool name."""
    definitions = []
    models_to_use = (
        {k: v for k, v in TOOL_INPUT_MODELS.items() if k in tool_names}
        if tool_names is not None
        else TOOL_INPUT_MODELS
    )
    for name, model in models_to_use.items():
        json_schema = model.model_json_schema()
        # Clean metadata not needed by OpenAI
        properties = json_schema.get("properties", {})
        required = json_schema.get("required", [])
        description = model.__doc__ or f"Execute {name}"

        definitions.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description.strip(),
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "required": required,
                    },
                },
            }
        )
    return definitions
