"""Approved reply vocabulary. Never insert a screen title, draft, meeting or model output."""

PROMPTS = {
    "preview": ("I'm ready. How can I help?", "אני מוכן. איך אפשר לעזור?"),
    "request": ("May I proceed?", "אפשר להמשיך?"),
    "record": ("Record this meeting? Only if everyone agrees.", "להקליט את הפגישה? רק אם כולם מסכימים."),
    "click": ("Click here?", "ללחוץ כאן?"),
    "double": ("Double click here?", "ללחוץ פעמיים?"),
    "right": ("Right click here?", "ללחוץ על הכפתור הימני?"),
    "move": ("Move the pointer?", "להזיז את הסמן?"),
    "locate": ("Point to the button?", "להצביע על הכפתור?"),
    "label": ("Click the highlighted button?", "ללחוץ על הכפתור המסומן?"),
    "switch": ("Switch windows?", "לעבור לחלון אחר?"),
    "website": ("Open the website in Chrome?", "לפתוח את האתר בכרום?"),
    "chrome": ("Open Chrome?", "לפתוח את כרום?"),
    "launch_calculator": ("Open Calculator?", "לפתוח את המחשבון?"),
    "launch_notepad": ("Open Notepad?", "לפתוח את פנקס הרשימות?"),
    "launch_photos": ("Open the Photos app?", "לפתוח את אפליקציית התמונות?"),
    "open_folder_downloads": ("Open your Downloads folder?", "לפתוח את תיקיית ההורדות?"),
    "open_folder_pictures": ("Open your Pictures folder?", "לפתוח את תיקיית התמונות?"),
    "open_folder_documents": ("Open your Documents folder?", "לפתוח את תיקיית המסמכים?"),
    "open_folder_music": ("Open your Music folder?", "לפתוח את תיקיית המוזיקה?"),
    "open_folder_videos": ("Open your Videos folder?", "לפתוח את תיקיית הסרטונים?"),
    "open_folder_desktop": ("Open your Desktop folder?", "לפתוח את תיקיית שולחן העבודה?"),
    "settings_sound": ("Open sound settings?", "לפתוח את הגדרות השמע?"),
    "settings_display": ("Open display settings?", "לפתוח את הגדרות התצוגה?"),
    "settings_bluetooth": ("Open Bluetooth settings?", "לפתוח את הגדרות הבלוטות׳?"),
    "settings_keyboard": ("Open keyboard settings?", "לפתוח את הגדרות המקלדת?"),
    "settings_text_size": ("Open text size settings?", "לפתוח את הגדרות גודל הטקסט?"),
    "photo_next": ("Go to the next photo?", "לעבור לתמונה הבאה?"),
    "photo_previous": ("Go to the previous photo?", "לעבור לתמונה הקודמת?"),
    "media_pause": ("Ask Windows to pause playback?", "לעצור את הנגינה?"),
    "media_resume": ("Ask Windows to resume playback?", "להמשיך את הנגינה?"),
    "sound_mute": (
        "Mute the default audio output? This can silence my voice.",
        "להשתיק את הקול במחשב? זה עלול להשתיק גם אותי.",
    ),
    "sound_unmute": ("Unmute the default audio output?", "להחזיר את הקול במחשב?"),
    "sound_on": ("Sound is on.", "הקול מופעל."),
    "opening": ("Opening it now.", "פותח עכשיו."),
    "media_sent": ("Playback request sent.", "בקשת הנגינה נשלחה."),
    "type": ("Type the text on screen?", "להקליד את הטקסט שמופיע במסך?"),
    "bind": ("Remember this window?", "לזכור את החלון הזה?"),
    "shortcut": ("Use the shortcut shown?", "להפעיל את קיצור המקלדת המוצג?"),
    "new_tab": ("Open a new tab?", "לפתוח לשונית חדשה?"),
    "close_tab": ("Close this tab?", "לסגור את הלשונית?"),
    "paste": ("Paste here?", "להדביק כאן?"),
    "copy": ("Copy the selection?", "להעתיק את הבחירה?"),
    "save": ("Save changes?", "לשמור את השינויים?"),
    "enter": ("Press Enter?", "ללחוץ על אנטר?"),
    "code3": ("Code three.", "הקוד הוא שלוש."),
    "code5": ("Code five.", "הקוד הוא חמש."),
    "code6": ("Code six.", "הקוד הוא שש."),
    "code7": ("Code seven.", "הקוד הוא שבע."),
    "code9": ("Code nine.", "הקוד הוא תשע."),
    "cancel": ("Cancelled.", "בוטל."),
    "expired": ("Approval expired.", "זמן האישור עבר."),
    "blocked": ("Please check the screen.", "צריך לבדוק את המסך."),
    "action": ("Input sent.", "הפעולה נשלחה."),
    "switched": ("Window switched.", "החלון הוחלף."),
    "clicked": ("Click sent.", "הלחיצה נשלחה."),
    "moved": ("Pointer moved.", "הסמן זז."),
    "typed": ("Text entered.", "הטקסט הוקלד."),
    "key": ("Shortcut sent.", "קיצור המקלדת נשלח."),
    "tab": ("Tab shortcut sent.", "הפקודה ללשונית נשלחה."),
    "launched": ("Opening Chrome.", "פותח את כרום."),
    "scroll_up": ("Scrolling up.", "גולל למעלה."),
    "scroll_down": ("Scrolling down.", "גולל למטה."),
    "grid": ("Grid on screen.", "הרשת על המסך."),
    "saved": ("Window remembered.", "החלון נשמר."),
    "paused": ("Recording paused.", "ההקלטה מושהית."),
    "stopped": ("Recording stopped.", "ההקלטה הסתיימה."),
    "ready": ("Listening.", "אני מקשיב."),
}


def phrase(command, *, before):
    kind = command.kind
    if before:
        if kind in ("open_folder", "launch", "settings", "media", "photo", "sound"):
            name = kind + "_" + command.value
            return name if name in PROMPTS else "request"
        if kind == "key":
            key = command.value.replace(" ", "_")
            return key if key in {"new_tab", "close_tab", "copy", "paste", "enter", "save"} else "shortcut"
        return {
            "current_page": "website",
            "site": "website",
            "link": "website",
            "app": "switch",
            "window": "switch",
            "bind": "bind",
            "type": "type",
            "label": "label",
            "locate": "locate",
            "record": "record",
            "click": "click",
            "double": "double",
            "right": "right",
            "move": "move",
            "chrome": "chrome",
        }.get(kind, "request")
    if kind in ("open_folder", "launch", "settings"):
        return "opening"
    if kind == "sound" and command.value == "unmute":
        return "sound_on"
    if kind == "media":
        return "media_sent"
    if kind == "key" and "tab" in command.value.split():
        return "tab"
    if kind == "scroll":
        return "scroll_up" if command.value == "up" else "scroll_down"
    return {
        "current_page": "launched",
        "site": "launched",
        "link": "launched",
        "chrome": "launched",
        "app": "switched",
        "window": "switched",
        "bind": "saved",
        "type": "typed",
        "label": "clicked",
        "locate": "moved",
        "click": "clicked",
        "double": "clicked",
        "right": "clicked",
        "move": "moved",
        "key": "key",
        "grid": "grid",
        "cancel": "cancel",
    }.get(kind, "action")
