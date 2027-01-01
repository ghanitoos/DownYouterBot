"""Internationalization for LoadingDown bot.

Five languages: German, English, Persian, Russian, Arabic.
The user's choice is persisted in data/languages.json so it survives
restarts. Users who have not chosen yet get a guess from their Telegram
language_code (if it is one of the five), otherwise English.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger("downyouter.i18n")

# Order shown in the language picker.
LANGUAGES: dict[str, str] = {
    "de": "🇩🇪 Deutsch",
    "en": "🇬🇧 English",
    "fa": "🇮🇷 فارسی",
    "ru": "🇷🇺 Русский",
    "ar": "🇸🇦 العربية",
}

DEFAULT_LANGUAGE = "en"

# Shown before the user has chosen; intentionally multilingual.
CHOOSE_LANGUAGE = (
    "🌐 Bitte wähle deine Sprache\n"
    "🌐 Choose your language\n"
    "🌐 زبان را انتخاب کن\n"
    "🌐 Выберите язык\n"
    "🌐 اختر لغتك"
)

TRANSLATIONS: dict[str, dict[str, str]] = {
    "de": {
        "welcome": (
            "⬇️ Willkommen bei LoadingDown! 👋\n"
            "Schick mir einfach einen Video-Link:\n"
            "▶️ YouTube  📸 Instagram  📘 Facebook  🌐 Web\n\n"
            "🎬 Qualität wählen oder 🎵 nur Audio (MP3) – direkt in Telegram abspielen.\n"
            "🆓 Kostenloses Tageslimit, das mit eingeladenen Freunden dauerhaft steigt.\n"
            "👥 Wer über deinen Einladungslink kommt, wird dein Kontakt: Ihr seht eure Videos, könnt 👍🏻/👎 geben, sie zu eurer Liste hinzufügen oder einander schicken.\n"
            "👤 In deinem Profil kannst du Anzeigename und Bio bearbeiten; unter 📥 findest du deine Downloads."
        ),
        "help": (
            "📖 Hilfe\n\n"
            "1. Schicke den Link zum Video.\n"
            "2. Wähle die Qualität oder 🎵 nur Audio (MP3).\n"
            "3. Verfolge Download- und Upload-Fortschritt in derselben Nachricht.\n\n"
            "Mehr Funktionen:\n"
            "• 🆓 Kostenloses Tageslimit; mit eingeladenen Freunden steigt es dauerhaft (Link in /profile).\n"
            "• 👥 Kontakte: Wer über deinen Einladungslink kommt, wird dein Kontakt. Unter /contacts seht ihr eure Videos, könnt 👍🏻/👎 geben, sie zu eurer Liste hinzufügen oder einander schicken.\n"
            "• 👤 /profile: Statistiken, Anzeigename und Bio bearbeiten. 📥 /downloads: deine Liste.\n\n"
            "Hinweise:\n"
            "• Private Videos oder Videos mit Anmeldung können nicht heruntergeladen werden.\n"
            "• Falls ein Download fehlschlägt, versuche es kurz darauf erneut oder wähle eine andere Qualität.\n"
            "• Mit /language kannst du die Sprache ändern.\n"
            "• Mit /start geht es von vorne los."
        ),
        "help_btn": "📖 Hilfe",
        "share_phone_btn": "📱 Handynummer teilen",
        "share_phone_prompt": "Optional: Tippe auf die Schaltfläche unten, um deine Handynummer mit dem Bot zu teilen. 📱",
        "phone_saved": "Danke! Deine Nummer wurde gespeichert. ✅",
        "phone_not_own": "Bitte teile nur deine eigene Nummer über die Schaltfläche. 🙂",
        "change_language_btn": "🌐 Sprache ändern",
        "language_saved": "✅ Sprache gespeichert: Deutsch",
        "no_link": "Ich habe keinen Link gefunden 🙂 Schicke mir den Link zu einem Video, z. B. von YouTube, Instagram oder Facebook.",
        "fetching_info": "🔎 Informationen werden von {source} geladen…",
        "video": "Video",
        "audio": "Audio",
        "duration_label": "⏱ Dauer: {duration}",
        "source_label": "🌐 Quelle: {source}",
        "source_youtube": "YouTube",
        "source_instagram": "Instagram",
        "source_facebook": "Facebook",
        "source_generic": "Internet",
        "choose_quality": "Wähle die gewünschte Qualität:",
        "quality_low": "144p • klein",
        "quality_best": "⭐ Beste Qualität",
        "audio_only_btn": "🎵 Nur Audio",
        "choose_audio_quality": "Wähle die Audioqualität:",
        "back_btn": "⬅️ Zurück",
        "done_audio": "✅ Fertig! Dein Audio ist bereit.",
        "stage_convert": "Konvertierung",
        "error_drm": "😕 Dieses Video wurde bei diesem Versuch mit DRM-Schutz zurückgegeben und konnte nicht heruntergeladen werden.\nVersuche es in einem Moment erneut; falls es wieder nicht klappt, wähle eine andere Qualität.",
        "error_login": "🔒 {source} verlangt für diesen Link eine Anmeldung, oder das Video ist privat.\nOhne Anmeldung können nur öffentliche Videos heruntergeladen werden. Versuche einen anderen Link.",
        "error_rejected": "😕 Die Quelle hat die Anfrage vorübergehend abgelehnt. Versuche es in einem Moment erneut.",
        "error_not_found": "😕 In diesem Link wurde kein Video gefunden, oder die Seite wird nicht unterstützt.\nStelle sicher, dass es ein direkter, öffentlicher Video-Link ist, und schicke ihn erneut.",
        "error_forbidden": "😕 Der Zugriff auf dieses Video wurde von der Quelle abgelehnt. Versuche es später oder mit einer anderen Qualität.",
        "error_too_large": "😕 Dieses Video ist größer als erlaubt. Wähle eine niedrigere Qualität.",
        "error_network": "🌐 Die Verbindung zur Quelle ist abgebrochen. Versuche es in einem Moment erneut.",
        "error_generic": "😕 Der Download ist fehlgeschlagen. Versuche es in einem Moment erneut oder wähle eine andere Qualität.",
        "done": "✅ Fertig! Dein Video ist bereit.",
        "again_btn": "🔁 Andere Qualität herunterladen",
        "resend_link": "Schicke den Link erneut, dann zeige ich die Qualitäten 🙂",
        "invalid_request": "Ungültige Anfrage.",
        "processing": "🎬 Wird verarbeitet",
        "stage_info": "Informationen",
        "stage_download": "Download",
        "stage_prepare": "Vorbereitung",
        "stage_upload": "Upload",
        "stage_send": "Senden",
        "of": "{done} von {total}",
        "speed_label": "Geschwindigkeit: {speed}",
        "eta_label": "Restzeit: {eta}",
        "elapsed_label": "Verstrichene Zeit: {elapsed}",
        "eta_seconds": "{s} Sekunden",
        "eta_minutes_seconds": "{m} Minuten und {s} Sekunden",
        "eta_hours_minutes": "{h} Stunden und {m} Minuten",
        "downloads_btn": "📥 Meine Downloads",
        "downloads_title": "📥 Deine Downloads (neueste zuerst)\nTippe auf einen Eintrag, um ihn erneut zu erhalten:",
        "downloads_empty": "📥 Du hast noch keine Downloads. Schicke mir einen Video-Link!",
        "prev_btn": "⬅️ Neuere",
        "next_btn": "Ältere ➡️",
        "resend_failed": "😕 Diese Datei ist nicht mehr verfügbar. Schicke den Link erneut.",
        "cmd_start": "🚀 Bot starten",
        "cmd_downloads": "📥 Meine Downloads",
        "cmd_language": "🌐 Sprache ändern",
        "cmd_help": "📖 Hilfe",
        "daily_limit_reached": "🌙 Dein Tageslimit von {limit} Downloads ist erreicht. Morgen kannst du wieder {limit} Videos herunterladen!",
        "no_access": "🔒 Dieser Bereich ist nur für Admins.",
        "delete_all_btn": "🗑️ Alle löschen",
        "delete_confirm": "🗑️ „{title}“ aus deiner Download-Liste löschen?\nNur der Eintrag in deiner Liste wird entfernt; die Datei bleibt für andere verfügbar.",
        "delete_all_confirm": "🗑️ Wirklich deine gesamte Download-Liste löschen?\nNur deine Liste wird geleert; die Dateien bleiben für andere verfügbar.",
        "delete_yes_btn": "✅ Ja, löschen",
        "delete_cancel_btn": "❌ Abbrechen",
        "deleted_done": "🗑️ Eintrag gelöscht.",
        "delete_all_done": "🗑️ Deine Download-Liste wurde geleert.",
        "profile_btn": "👤 Mein Profil",
        "cmd_profile": "👤 Mein Profil und Statistiken",
        "cmd_admin": "👑 Admin-Panel",
        "source_tiktok": "TikTok",
        "source_others": "Andere",
        "daily_file_limit_reached": "🌙 Dein Tageslimit von {limit} Dateien ist erreicht. Morgen wird es zurückgesetzt, dann kannst du wieder herunterladen! 📊 Sieh dir dein Profil an: /profile",
        "daily_size_limit_reached": "🌙 Dein Tageslimit von {limit} ist erreicht. Morgen wird es zurückgesetzt, dann kannst du wieder herunterladen! 📊 Sieh dir dein Profil an: /profile",
        "daily_size_too_big": "📦 Diese Qualität ist ca. {size} groß, aber heute bleiben dir nur {remaining}. Wähle bitte eine niedrigere Qualität. 🙂",
        "profile_member_since": "📅 Mitglied seit {date}",
        "profile_language": "🌐 Sprache: {language}",
        "profile_account_free": "🆓 Kontotyp: Kostenlos",
        "profile_account_admin": "👑 Kontotyp: Admin",
        "profile_limit_line": "🔐 Tageslimit: [ {size} / {files} Dateien ]",
        "profile_limit_admin_line": "🔐 Tageslimit: unbegrenzt ♾️",
        "profile_limit_custom_line": "🔐 Tageslimit (speziell für dich): [ {size} / {files} Dateien ]",
        "profile_unlimited": "unbegrenzt ♾️",
        "profile_referral_line": "🎁 Einladungslink: {link}",
        "profile_friends_line": "👥 Eingeladene Freunde: {count}",
        "profile_reward_line": "🎁 Einladungsbonus (Stufe {level}): +{files} Dateien und +{size} — noch {needed} Freund(e) bis zur nächsten Stufe",
        "profile_reward_max_line": "🎁 Einladungsbonus (Stufe {level}): +{files} Dateien und +{size} — maximaler Bonus aktiv 🏆",
        "referral_limit_hint": "🎁 Lade Freunde ein und erhöhe dein Tageslimit dauerhaft! Dein Einladungslink steht in /profile.",
        "referral_joined_notice": "🎉 Ein Freund ist über deinen Einladungslink beigetreten! (Gesamt: {count})",
        "referral_level_up_notice": "🏆 Stufe {level} erreicht! Dein Tageslimit ist jetzt {files} Dateien / {size}.",
        "profile_today_title": "☀️ Heute heruntergeladen:",
        "profile_alltime_title": "🌎 Insgesamt heruntergeladen:",
        "profile_files_word": "Dateien",
        "profile_remaining": "✨ Heute noch übrig: {files} Dateien • {size}",
        "profile_limit_full_hint": "🌙 Dein Tageslimit ist voll. Morgen wird es zurückgesetzt!",
        "profile_limit_near_hint": "⚠️ Du bist nah an deinem Tageslimit.",
        "invite_btn": "🎁 Freunde einladen",
        "refresh_btn": "🔄 Aktualisieren",
        "invite_text": "⬇️ Lade Videos von YouTube, Instagram und mehr direkt in Telegram herunter – kostenlos! Probier es aus: {link}",
        "contacts_btn": "👥 Meine Kontakte",
        "cmd_contacts": "👥 Meine Kontakte",
        "contacts_title": "👥 Deine Kontakte ({count})\nKontakte entstehen durch Einladungen: Wer über deinen Link beitritt, erscheint hier – und du kannst Videos direkt im Bot mit ihnen teilen.",
        "contacts_empty": "👥 Du hast noch keine Kontakte.\nLade Freunde mit deinem persönlichen Link ein; wer darüber startet, wird dein Kontakt und ihr könnt Videos direkt im Bot teilen:\n{link}",
        "contact_inviter": "hat dich eingeladen",
        "contact_invited": "von dir eingeladen",
        "share_btn": "📤 Mit Kontakt teilen",
        "share_pick_title": "📤 „{title}“ teilen mit:",
        "share_no_contacts": "👥 Du hast noch keine Kontakte zum Teilen.\nLade Freunde mit deinem Link ein; wer darüber startet, wird dein Kontakt:\n{link}",
        "share_received_line": "📤 {name} hat das mit dir geteilt",
        "share_done": "✅ An {name} gesendet",
        "share_failed": "😕 Senden an {name} ist fehlgeschlagen. Vielleicht hat die Person den Bot blockiert.",
        "share_limit": "🌙 Dein Tageslimit von {limit} Teilvorgängen ist erreicht. Morgen geht es wieder!",
        "share_not_contact": "🔒 Du kannst nur mit deinen Kontakten teilen.",
        "my_videos_btn": "🎬 Meine Videos",
        "contact_videos_btn": "🎬 Videos ansehen",
        "contact_profile_videos_count": "🎬 Videos/Downloads: {count}",
        "contact_not_allowed": "🔒 Du kannst nur Profile deiner Kontakte ansehen.",
        "contacts_tap_hint": "Tippe auf einen Kontakt, um sein Profil und seine Videos zu sehen.",
        "profile_videos_title": "🎬 Videos von {name}\nTippe auf eine Nummer, um das Video zu öffnen:",
        "profile_videos_empty": "🎬 {name} hat noch keine Videos.",
        "profile_from_line": "🎬 Aus dem Profil von {name}",
        "profile_send_failed": "😕 Diese Datei konnte nicht gesendet werden.",
        "profile_limit": "🌙 Dein Tageslimit von {limit} Profil-Sendungen ist erreicht. Morgen geht es wieder!",
        "add_to_list_btn": "➕ Zu meiner Liste",
        "added_to_list": "✅ Zu deiner Liste hinzugefügt",
        "already_in_list": "ℹ️ Das ist schon in deiner Liste",
        "like_notice": "👍🏻 {name} hat dein Video gelikt: {title}",
        "like_btn": "👍🏻 Like",
        "dislike_btn": "👎 Dislike",
        "get_video_btn": "▶️ Video erhalten",
        "back_list_btn": "🔙 Zurück zur Liste",
        "video_votes_line": "👍🏻 {likes} Likes • 👎 {dislikes} Dislikes • 👁 {views} Aufrufe",
        "delete_item_btn": "🗑️ Löschen",
        "profile_likes_line": "👍🏻 Erhaltene Likes: {count}",
        "back_contacts_btn": "⬅️ Kontakte",
        "back_profile_btn": "⬅️ Profil",
        "edit_profile_btn": "✏️ Profil bearbeiten",
        "edit_profile_title": "✏️ Profil bearbeiten",
        "edit_profile_name_line": "👤 Anzeigename: {name}",
        "edit_profile_bio_line": "📝 Bio: {bio}",
        "edit_profile_bio_empty": "📝 Bio: —",
        "edit_name_btn": "👤 Anzeigename ändern",
        "reset_name_btn": "↩️ Telegram-Name verwenden",
        "edit_bio_btn": "📝 Bio ändern",
        "delete_bio_btn": "🗑️ Bio löschen",
        "edit_name_prompt": "👤 Schicke deinen neuen Anzeigenamen (max. {limit} Zeichen). Kontakte sehen diesen Namen.",
        "edit_bio_prompt": "📝 Schicke deine neue Bio (max. {limit} Zeichen). Sie steht in deinem Profil für deine Kontakte.",
        "edit_name_saved": "✅ Anzeigename gespeichert.",
        "edit_bio_saved": "✅ Bio gespeichert.",
        "edit_name_reset_done": "↩️ Dein Telegram-Name wird wieder angezeigt.",
        "edit_bio_deleted": "🗑️ Bio gelöscht.",
        "edit_name_too_long": "⚠️ Der Name ist zu lang (max. {limit} Zeichen). Schicke einen kürzeren oder brich ab.",
        "edit_bio_too_long": "⚠️ Die Bio ist zu lang (max. {limit} Zeichen). Schicke eine kürzere oder brich ab.",
        "edit_invalid_empty": "⚠️ Das war leer. Schicke einen Text oder brich ab.",
        "unknown_size": "unbekannt",
    },
    "en": {
        "welcome": (
            "⬇️ Welcome to LoadingDown! 👋\n"
            "Just send a video link:\n"
            "▶️ YouTube  📸 Instagram  📘 Facebook  🌐 Web\n\n"
            "🎬 Pick a quality or 🎵 audio only (MP3) – play it right in Telegram.\n"
            "🆓 A free daily limit that grows for good when you invite friends.\n"
            "👥 Anyone who joins with your invite link becomes your contact: you can see each other's videos, 👍🏻/👎 them, add them to your list, or send them to each other.\n"
            "👤 Edit your display name and bio in your profile; find your videos under 📥 My downloads."
        ),
        "help": (
            "📖 Help\n\n"
            "1. Send the video link.\n"
            "2. Choose a quality or 🎵 audio only (MP3).\n"
            "3. Watch download and upload progress in the same message.\n\n"
            "More features:\n"
            "• 🆓 A free daily limit that grows for good when you invite friends (link in /profile).\n"
            "• 👥 Contacts: anyone who joins with your invite link becomes your contact. In /contacts you can see each other's videos, 👍🏻/👎 them, add them to your list, or send them to each other.\n"
            "• 👤 /profile: stats, edit your display name and bio. 📥 /downloads: your list.\n\n"
            "Notes:\n"
            "• Private videos or videos that require sign-in can't be downloaded.\n"
            "• If a download fails, try again in a moment or pick another quality.\n"
            "• Use /language to change the language.\n"
            "• Use /start to start over."
        ),
        "help_btn": "📖 Help",
        "share_phone_btn": "📱 Share mobile number",
        "share_phone_prompt": "Optional: tap the button below to share your mobile number with the bot. 📱",
        "phone_saved": "Thank you! Your number has been saved. ✅",
        "phone_not_own": "Please share only your own number using the button. 🙂",
        "change_language_btn": "🌐 Change language",
        "language_saved": "✅ Language saved: English",
        "no_link": "I couldn't find a link 🙂 Send me a video link, e.g. from YouTube, Instagram or Facebook.",
        "fetching_info": "🔎 Fetching info from {source}…",
        "video": "Video",
        "audio": "Audio",
        "duration_label": "⏱ Duration: {duration}",
        "source_label": "🌐 Source: {source}",
        "source_youtube": "YouTube",
        "source_instagram": "Instagram",
        "source_facebook": "Facebook",
        "source_generic": "the web",
        "choose_quality": "Choose the quality you want:",
        "quality_low": "144p • small",
        "quality_best": "⭐ Best quality",
        "audio_only_btn": "🎵 Audio only",
        "choose_audio_quality": "Choose the audio quality:",
        "back_btn": "⬅️ Back",
        "done_audio": "✅ Done! Your audio is ready.",
        "stage_convert": "Converting",
        "error_drm": "😕 This video came back DRM-protected on this attempt and couldn't be downloaded.\nTry again in a moment; if it still fails, pick another quality.",
        "error_login": "🔒 {source} requires sign-in for this link, or the video is private.\nOnly public videos can be downloaded without sign-in. Try another link.",
        "error_rejected": "😕 The source temporarily rejected the request. Try again in a moment.",
        "error_not_found": "😕 No video was found at this link, or the site isn't supported.\nMake sure it's a direct, public video link and send it again.",
        "error_forbidden": "😕 Access to this video was denied by the source. Try again later or with another quality.",
        "error_too_large": "😕 This video is larger than the allowed limit. Choose a lower quality.",
        "error_network": "🌐 The connection to the source was lost. Try again in a moment.",
        "error_generic": "😕 The download failed. Try again in a moment or pick another quality.",
        "done": "✅ Done! Your video is ready.",
        "again_btn": "🔁 Download another quality",
        "resend_link": "Send the link again and I'll show the qualities 🙂",
        "invalid_request": "Invalid request.",
        "processing": "🎬 Processing",
        "stage_info": "Info",
        "stage_download": "Download",
        "stage_prepare": "Preparing",
        "stage_upload": "Upload",
        "stage_send": "Sending",
        "of": "{done} of {total}",
        "speed_label": "Speed: {speed}",
        "eta_label": "Time left: {eta}",
        "elapsed_label": "Elapsed: {elapsed}",
        "eta_seconds": "{s} seconds",
        "eta_minutes_seconds": "{m} minutes and {s} seconds",
        "eta_hours_minutes": "{h} hours and {m} minutes",
        "downloads_btn": "📥 My downloads",
        "downloads_title": "📥 Your downloads (newest first)\nTap an item to receive it again:",
        "downloads_empty": "📥 You have no downloads yet. Send me a video link!",
        "prev_btn": "⬅️ Newer",
        "next_btn": "Older ➡️",
        "resend_failed": "😕 This file is no longer available. Send the link again.",
        "cmd_start": "🚀 Start",
        "cmd_downloads": "📥 My downloads",
        "cmd_language": "🌐 Change language",
        "cmd_help": "📖 Help",
        "daily_limit_reached": "🌙 You have reached today's limit of {limit} downloads. Tomorrow you can download {limit} more!",
        "no_access": "🔒 This area is for admins only.",
        "delete_all_btn": "🗑️ Delete all",
        "delete_confirm": "🗑️ Delete “{title}” from your download list?\nOnly the entry in your list is removed; the file stays available for others.",
        "delete_all_confirm": "🗑️ Really delete your whole download list?\nOnly your list is cleared; the files stay available for others.",
        "delete_yes_btn": "✅ Yes, delete",
        "delete_cancel_btn": "❌ Cancel",
        "deleted_done": "🗑️ Item deleted.",
        "delete_all_done": "🗑️ Your download list has been cleared.",
        "profile_btn": "👤 My profile",
        "cmd_profile": "👤 My profile & stats",
        "cmd_admin": "👑 Admin panel",
        "source_tiktok": "TikTok",
        "source_others": "Others",
        "daily_file_limit_reached": "🌙 You have reached today's limit of {limit} files. It resets tomorrow, then you can download again! 📊 See your profile: /profile",
        "daily_size_limit_reached": "🌙 You have reached today's limit of {limit}. It resets tomorrow, then you can download again! 📊 See your profile: /profile",
        "daily_size_too_big": "📦 This quality is about {size}, but only {remaining} is left today. Please choose a lower quality. 🙂",
        "profile_member_since": "📅 Member since {date}",
        "profile_language": "🌐 Language: {language}",
        "profile_account_free": "🆓 Account type: Free",
        "profile_account_admin": "👑 Account type: Admin",
        "profile_limit_line": "🔐 Daily limit: [ {size} / {files} files ]",
        "profile_limit_admin_line": "🔐 Daily limit: unlimited ♾️",
        "profile_limit_custom_line": "🔐 Daily limit (set specially for you): [ {size} / {files} files ]",
        "profile_unlimited": "unlimited ♾️",
        "profile_referral_line": "🎁 Referral link: {link}",
        "profile_friends_line": "👥 Invited friends: {count}",
        "profile_reward_line": "🎁 Invite reward (level {level}): +{files} files and +{size} — {needed} more friend(s) to the next level",
        "profile_reward_max_line": "🎁 Invite reward (level {level}): +{files} files and +{size} — maximum reward active 🏆",
        "referral_limit_hint": "🎁 Invite friends to permanently raise your daily limit! Your invite link is in /profile.",
        "referral_joined_notice": "🎉 A friend joined with your invite link! (Total: {count})",
        "referral_level_up_notice": "🏆 Level {level} reached! Your daily limit is now {files} files / {size}.",
        "profile_today_title": "☀️ Downloaded today:",
        "profile_alltime_title": "🌎 Downloaded all time:",
        "profile_files_word": "files",
        "profile_remaining": "✨ Left today: {files} files • {size}",
        "profile_limit_full_hint": "🌙 Today's limit is full. It resets tomorrow!",
        "profile_limit_near_hint": "⚠️ You are close to today's limit.",
        "invite_btn": "🎁 Invite friends",
        "refresh_btn": "🔄 Refresh",
        "invite_text": "⬇️ Download videos from YouTube, Instagram and more right in Telegram – free! Try it: {link}",
        "contacts_btn": "👥 My contacts",
        "cmd_contacts": "👥 My contacts",
        "contacts_title": "👥 Your contacts ({count})\nContacts come from invites: anyone who joins with your link appears here, and you can share videos with them right inside the bot.",
        "contacts_empty": "👥 You have no contacts yet.\nInvite friends with your personal link; anyone who starts through it becomes your contact and you can share videos inside the bot:\n{link}",
        "contact_inviter": "invited you",
        "contact_invited": "invited by you",
        "share_btn": "📤 Share with contact",
        "share_pick_title": "📤 Share “{title}” with:",
        "share_no_contacts": "👥 You have no contacts to share with yet.\nInvite friends with your link; anyone who starts through it becomes your contact:\n{link}",
        "share_received_line": "📤 {name} shared this with you",
        "share_done": "✅ Sent to {name}",
        "share_failed": "😕 Sending to {name} failed. They may have blocked the bot.",
        "share_limit": "🌙 You have reached today's limit of {limit} shares. Try again tomorrow!",
        "share_not_contact": "🔒 You can only share with your contacts.",
        "my_videos_btn": "🎬 My videos",
        "contact_videos_btn": "🎬 Their videos",
        "contact_profile_videos_count": "🎬 Videos/downloads: {count}",
        "contact_not_allowed": "🔒 You can only view your contacts' profiles.",
        "contacts_tap_hint": "Tap a contact to see their profile and videos.",
        "profile_videos_title": "🎬 {name}'s videos\nTap a number to open the video:",
        "profile_videos_empty": "🎬 {name} has no videos yet.",
        "profile_from_line": "🎬 From {name}'s profile",
        "profile_send_failed": "😕 This file could not be sent.",
        "profile_limit": "🌙 You have reached today's limit of {limit} profile sends. Try again tomorrow!",
        "add_to_list_btn": "➕ Add to my list",
        "added_to_list": "✅ Added to your list",
        "already_in_list": "ℹ️ This is already in your list",
        "like_notice": "👍🏻 {name} liked your video: {title}",
        "like_btn": "👍🏻 Like",
        "dislike_btn": "👎 Dislike",
        "get_video_btn": "▶️ Get video",
        "back_list_btn": "🔙 Back to list",
        "video_votes_line": "👍🏻 {likes} likes • 👎 {dislikes} dislikes • 👁 {views} views",
        "delete_item_btn": "🗑️ Delete",
        "profile_likes_line": "👍🏻 Likes received: {count}",
        "back_contacts_btn": "⬅️ Contacts",
        "back_profile_btn": "⬅️ Profile",
        "edit_profile_btn": "✏️ Edit profile",
        "edit_profile_title": "✏️ Edit profile",
        "edit_profile_name_line": "👤 Display name: {name}",
        "edit_profile_bio_line": "📝 Bio: {bio}",
        "edit_profile_bio_empty": "📝 Bio: —",
        "edit_name_btn": "👤 Change display name",
        "reset_name_btn": "↩️ Use Telegram name",
        "edit_bio_btn": "📝 Change bio",
        "delete_bio_btn": "🗑️ Delete bio",
        "edit_name_prompt": "👤 Send your new display name (max {limit} characters). Contacts will see this name.",
        "edit_bio_prompt": "📝 Send your new bio (max {limit} characters). Contacts will see it on your profile.",
        "edit_name_saved": "✅ Display name saved.",
        "edit_bio_saved": "✅ Bio saved.",
        "edit_name_reset_done": "↩️ Your Telegram name will be shown again.",
        "edit_bio_deleted": "🗑️ Bio deleted.",
        "edit_name_too_long": "⚠️ That name is too long (max {limit} characters). Send a shorter one or cancel.",
        "edit_bio_too_long": "⚠️ That bio is too long (max {limit} characters). Send a shorter one or cancel.",
        "edit_invalid_empty": "⚠️ That was empty. Send some text or cancel.",
        "unknown_size": "unknown",
    },
    "fa": {
        "welcome": (
            "⬇️ به لودینگ‌داون خوش آمدی! 👋\n"
            "فقط لینک ویدیو را بفرست:\n"
            "▶️ یوتیوب  📸 اینستاگرام  📘 فیس‌بوک  🌐 وب\n\n"
            "🎬 کیفیت را انتخاب کن یا 🎵 فقط صدا (MP3) بگیر؛ ویدیو مستقیم در تلگرام پخش می‌شود.\n"
            "🆓 سقف روزانه رایگان است و با دعوت دوستان برای همیشه بیشتر می‌شود.\n"
            "👥 هر کسی با لینک دعوتت وارد شود مخاطبت می‌شود؛ ویدیوهای همدیگر را می‌بینید، 👍🏻/👎 می‌کنید، به لیست خودتان اضافه می‌کنید یا برای هم می‌فرستید.\n"
            "👤 در پروفایلت نام نمایشی و بیویت را ویرایش کن؛ ویدیوهایت در 📥 دانلودهای من است."
        ),
        "help": (
            "📖 راهنما\n\n"
            "۱. لینک ویدیو را بفرست.\n"
            "۲. کیفیت را انتخاب کن یا 🎵 فقط صدا (MP3) بگیر.\n"
            "۳. پیشرفت دانلود و آپلود را در همان پیام ببین.\n\n"
            "قابلیت‌های دیگر:\n"
            "• 🆓 سقف روزانه رایگان است و با دعوت دوستان برای همیشه بیشتر می‌شود (لینک دعوت در /profile).\n"
            "• 👥 مخاطب‌ها: هر کسی با لینک دعوتت وارد شود مخاطبت می‌شود. در /contacts ویدیوهای همدیگر را می‌بینید، 👍🏻/👎 می‌کنید، به لیست خودتان اضافه می‌کنید یا برای هم می‌فرستید.\n"
            "• 👤 /profile: آمار و ویرایش نام نمایشی و بیو. 📥 /downloads: لیست ویدیوهایت.\n\n"
            "نکته‌ها:\n"
            "• ویدیوهای خصوصی یا نیازمند ورود به حساب، قابل دانلود نیستند.\n"
            "• اگر دانلود خطا داد، چند لحظه بعد دوباره تلاش کن یا کیفیت دیگری را امتحان کن.\n"
            "• برای تغییر زبان /language را بزن.\n"
            "• برای شروع دوباره /start را بزن."
        ),
        "help_btn": "📖 راهنما",
        "share_phone_btn": "📱 اشتراک شماره موبایل",
        "share_phone_prompt": "اختیاری: برای اشتراک شماره موبایلت با ربات، دکمه‌ی زیر را بزن. 📱",
        "phone_saved": "ممنون! شماره‌ات ذخیره شد. ✅",
        "phone_not_own": "لطفاً فقط شماره‌ی خودت را با دکمه اشتراک بگذار. 🙂",
        "change_language_btn": "🌐 تغییر زبان",
        "language_saved": "✅ زبان ذخیره شد: فارسی",
        "no_link": "لینکی پیدا نکردم 🙂 لینک ویدیو را بفرست؛ مثلاً از یوتیوب، اینستاگرام یا فیس‌بوک.",
        "fetching_info": "🔎 در حال دریافت اطلاعات از {source}…",
        "video": "ویدیو",
        "audio": "صدا",
        "duration_label": "⏱ مدت: {duration}",
        "source_label": "🌐 منبع: {source}",
        "source_youtube": "یوتیوب",
        "source_instagram": "اینستاگرام",
        "source_facebook": "فیس‌بوک",
        "source_generic": "اینترنت",
        "choose_quality": "کیفیت موردنظرت را انتخاب کن:",
        "quality_low": "144p • کم‌حجم",
        "quality_best": "⭐ بهترین کیفیت",
        "audio_only_btn": "🎵 فقط صدا",
        "choose_audio_quality": "کیفیت صدا را انتخاب کن:",
        "back_btn": "⬅️ بازگشت",
        "done_audio": "✅ انجام شد! فایل صوتی آماده است.",
        "stage_convert": "تبدیل به صدا",
        "error_drm": "😕 این ویدیو در این تلاش با قفل DRM برگشت و دانلود نشد.\nچند لحظه بعد دوباره تلاش کن؛ اگر باز هم نشد، کیفیت دیگری را امتحان کن.",
        "error_login": "🔒 {source} برای این لینک ورود به حساب می‌خواهد یا ویدیو خصوصی است.\nفقط ویدیوهای عمومی بدون لاگین قابل دانلودند. لینک دیگری را امتحان کن.",
        "error_rejected": "😕 منبع موقتاً درخواست را رد کرد. چند لحظه بعد دوباره تلاش کن.",
        "error_not_found": "😕 در این لینک ویدیویی پیدا نشد یا سایتش پشتیبانی نمی‌شود.\nمطمئن شو لینک مستقیم ویدیو و عمومی است، بعد دوباره بفرست.",
        "error_forbidden": "😕 دسترسی به این ویدیو از سمت منبع رد شد. چند لحظه بعد یا با کیفیت دیگر تلاش کن.",
        "error_too_large": "😕 حجم این ویدیو از سقف مجاز بیشتر است. کیفیت پایین‌تری را انتخاب کن.",
        "error_network": "🌐 اتصال به منبع قطع شد. چند لحظه بعد دوباره تلاش کن.",
        "error_generic": "😕 دانلود انجام نشد. چند لحظه بعد دوباره تلاش کن یا کیفیت دیگری را امتحان کن.",
        "done": "✅ انجام شد! ویدیو آماده است.",
        "again_btn": "🔁 دانلود کیفیت دیگر",
        "resend_link": "لینک را دوباره بفرست تا کیفیت‌ها را نشان بدهم 🙂",
        "invalid_request": "درخواست نامعتبر است.",
        "processing": "🎬 در حال پردازش",
        "stage_info": "دریافت اطلاعات",
        "stage_download": "دانلود",
        "stage_prepare": "آماده‌سازی",
        "stage_upload": "آپلود",
        "stage_send": "ارسال",
        "of": "{done} از {total}",
        "speed_label": "سرعت: {speed}",
        "eta_label": "زمان باقی‌مانده: {eta}",
        "elapsed_label": "زمان سپری‌شده: {elapsed}",
        "eta_seconds": "{s} ثانیه",
        "eta_minutes_seconds": "{m} دقیقه و {s} ثانیه",
        "eta_hours_minutes": "{h} ساعت و {m} دقیقه",
        "downloads_btn": "📥 دانلودهای من",
        "downloads_title": "📥 دانلودهای تو (جدیدترین اول)\nروی هر مورد بزن تا دوباره برایت ارسال شود:",
        "downloads_empty": "📥 هنوز دانلودی نداری. یک لینک ویدیو بفرست!",
        "prev_btn": "⬅️ جدیدترها",
        "next_btn": "قدیمی‌ترها ➡️",
        "resend_failed": "😕 این فایل دیگر در دسترس نیست. لینک را دوباره بفرست.",
        "cmd_start": "🚀 شروع",
        "cmd_downloads": "📥 دانلودهای من",
        "cmd_language": "🌐 تغییر زبان",
        "cmd_help": "📖 راهنما",
        "daily_limit_reached": "🌙 سقف دانلود امروزت ({limit} تا) تمام شد. فردا دوباره می‌توانی {limit} دانلود داشته باشی!",
        "no_access": "🔒 این بخش فقط برای ادمین‌هاست.",
        "delete_all_btn": "🗑️ حذف همه",
        "delete_confirm": "🗑️ «{title}» از لیست دانلودهایت حذف شود؟\nفقط از تاریخچه‌ی خودت حذف می‌شود؛ فایل برای بقیه در دسترس می‌ماند.",
        "delete_all_confirm": "🗑️ کل لیست دانلودهایت حذف شود؟\nفقط تاریخچه‌ی خودت پاک می‌شود؛ فایل‌ها برای بقیه در دسترس می‌مانند.",
        "delete_yes_btn": "✅ بله، حذف کن",
        "delete_cancel_btn": "❌ انصراف",
        "deleted_done": "🗑️ آیتم حذف شد.",
        "delete_all_done": "🗑️ لیست دانلودهایت پاک شد.",
        "profile_btn": "👤 پروفایل من",
        "cmd_profile": "👤 پروفایل و آمار من",
        "cmd_admin": "👑 پنل مدیریت",
        "source_tiktok": "تیک‌تاک",
        "source_others": "سایر",
        "daily_file_limit_reached": "🌙 سقف امروزت ({limit} فایل) تمام شد. فردا ریست می‌شود و دوباره می‌توانی دانلود کنی! 📊 پروفایلت را ببین: /profile",
        "daily_size_limit_reached": "🌙 سقف حجم امروزت ({limit}) تمام شد. فردا ریست می‌شود و دوباره می‌توانی دانلود کنی! 📊 پروفایلت را ببین: /profile",
        "daily_size_too_big": "📦 حجم این کیفیت حدود {size} است، ولی امروز فقط {remaining} برایت مانده. لطفاً کیفیت پایین‌تری انتخاب کن. 🙂",
        "profile_member_since": "📅 عضو از {date}",
        "profile_language": "🌐 زبان: {language}",
        "profile_account_free": "🆓 نوع حساب: رایگان",
        "profile_account_admin": "👑 نوع حساب: ادمین",
        "profile_limit_line": "🔐 سقف روزانه: [ {size} / {files} فایل ]",
        "profile_limit_admin_line": "🔐 سقف روزانه: نامحدود ♾️",
        "profile_limit_custom_line": "🔐 سقف روزانه\u200cی اختصاصی: [ {size} / {files} فایل ]",
        "profile_unlimited": "نامحدود ♾️",
        "profile_referral_line": "🎁 لینک دعوت: {link}",
        "profile_friends_line": "👥 دوستان دعوت‌شده: {count}",
        "profile_reward_line": "🎁 پاداش دعوت (سطح {level}): +{files} فایل و +{size} — {needed} دوست دیگر تا سطح بعدی",
        "profile_reward_max_line": "🎁 پاداش دعوت (سطح {level}): +{files} فایل و +{size} — حداکثر پاداش فعال است 🏆",
        "referral_limit_hint": "🎁 با دعوت دوستان سقف روزانه\u200cات برای همیشه بیشتر می\u200cشود! لینک دعوتت در /profile است.",
        "referral_joined_notice": "🎉 یک دوست با لینک دعوتت وارد شد! (مجموع: {count})",
        "referral_level_up_notice": "🏆 به سطح {level} رسیدی! سقف روزانه\u200cات حالا {files} فایل / {size} است.",
        "profile_today_title": "☀️ دانلود امروز:",
        "profile_alltime_title": "🌎 دانلود کل دوران:",
        "profile_files_word": "فایل",
        "profile_remaining": "✨ باقی‌مانده‌ی امروز: {files} فایل • {size}",
        "profile_limit_full_hint": "🌙 سقف امروزت پر شده؛ فردا ریست می‌شود!",
        "profile_limit_near_hint": "⚠️ به سقف امروزت نزدیک شده‌ای.",
        "invite_btn": "🎁 دعوت دوستان",
        "refresh_btn": "🔄 به‌روزرسانی",
        "invite_text": "⬇️ ویدیوهای یوتیوب، اینستاگرام و بقیه را مستقیم در تلگرام دانلود کن؛ رایگان! امتحانش کن: {link}",
        "contacts_btn": "👥 مخاطب‌های من",
        "cmd_contacts": "👥 مخاطب‌های من",
        "contacts_title": "👥 مخاطب‌های تو ({count})\nمخاطب‌ها از دعوت ساخته می‌شوند: هر کس با لینک تو وارد شود اینجا می‌آید و می‌توانی داخل خود ربات ویدیو با او به اشتراک بگذاری.",
        "contacts_empty": "👥 هنوز مخاطبی نداری.\nبا لینک شخصی‌ات دوستان را دعوت کن؛ هر کس با آن استارت کند مخاطبت می‌شود و می‌توانید داخل ربات ویدیو به اشتراک بگذارید:\n{link}",
        "contact_inviter": "تو را دعوت کرده",
        "contact_invited": "دعوت‌شده‌ی تو",
        "share_btn": "📤 اشتراک با مخاطب",
        "share_pick_title": "📤 «{title}» با چه کسی به اشتراک گذاشته شود؟",
        "share_no_contacts": "👥 هنوز مخاطبی برای اشتراک‌گذاری نداری.\nبا لینکت دوستان را دعوت کن؛ هر کس با آن استارت کند مخاطبت می‌شود:\n{link}",
        "share_received_line": "📤 {name} این را با تو به اشتراک گذاشت",
        "share_done": "✅ برای {name} ارسال شد",
        "share_failed": "😕 ارسال برای {name} نشد؛ شاید ربات را بلاک کرده باشد.",
        "share_limit": "🌙 سقف اشتراک‌گذاری امروزت ({limit} بار) تمام شد. فردا دوباره می‌توانی!",
        "share_not_contact": "🔒 فقط با مخاطب‌های خودت می‌توانی به اشتراک بگذاری.",
        "my_videos_btn": "🎬 ویدیوهای من",
        "contact_videos_btn": "🎬 ویدیوهای او",
        "contact_profile_videos_count": "🎬 ویدیوها/دانلودها: {count}",
        "contact_not_allowed": "🔒 فقط پروفایل مخاطب‌های خودت را می‌توانی ببینی.",
        "contacts_tap_hint": "روی هر مخاطب بزن تا پروفایل و ویدیوهایش را ببینی.",
        "profile_videos_title": "🎬 ویدیوهای {name}\nروی شماره‌ی هر ویدیو بزن تا باز شود:",
        "profile_videos_empty": "🎬 {name} هنوز ویدیویی ندارد.",
        "profile_from_line": "🎬 از پروفایل {name}",
        "profile_send_failed": "😕 این فایل ارسال نشد.",
        "profile_limit": "🌙 سقف ارسال از پروفایل امروزت ({limit} بار) تمام شد. فردا دوباره می‌توانی!",
        "add_to_list_btn": "➕ افزودن به لیست من",
        "added_to_list": "✅ به لیستت اضافه شد",
        "already_in_list": "ℹ️ قبلاً در لیستت هست",
        "like_notice": "👍🏻 {name} ویدیوی تو را لایک کرد: {title}",
        "like_btn": "👍🏻 لایک",
        "dislike_btn": "👎 دیسلایک",
        "get_video_btn": "▶️ دریافت ویدیو",
        "back_list_btn": "🔙 برگشت به لیست",
        "video_votes_line": "👍🏻 {likes} لایک • 👎 {dislikes} دیسلایک • 👁 {views} بازدید",
        "delete_item_btn": "🗑️ حذف",
        "profile_likes_line": "👍🏻 لایک\u200cهای گرفته\u200cشده: {count}",
        "back_contacts_btn": "⬅️ مخاطب‌ها",
        "back_profile_btn": "⬅️ پروفایل",
        "edit_profile_btn": "✏️ ویرایش پروفایل",
        "edit_profile_title": "✏️ ویرایش پروفایل",
        "edit_profile_name_line": "👤 نام نمایشی: {name}",
        "edit_profile_bio_line": "📝 بیو: {bio}",
        "edit_profile_bio_empty": "📝 بیو: —",
        "edit_name_btn": "👤 تغییر نام نمایشی",
        "reset_name_btn": "↩️ برگشت به نام تلگرام",
        "edit_bio_btn": "📝 تغییر بیو",
        "delete_bio_btn": "🗑️ پاک‌کردن بیو",
        "edit_name_prompt": "👤 نام نمایشی جدیدت را بفرست (حداکثر {limit} کاراکتر). مخاطب‌ها همین نام را می‌بینند.",
        "edit_bio_prompt": "📝 بیوی جدیدت را بفرست (حداکثر {limit} کاراکتر). در پروفایلت برای مخاطب‌ها نشان داده می‌شود.",
        "edit_name_saved": "✅ نام نمایشی ذخیره شد.",
        "edit_bio_saved": "✅ بیو ذخیره شد.",
        "edit_name_reset_done": "↩️ از این به بعد نام تلگرامت نشان داده می‌شود.",
        "edit_bio_deleted": "🗑️ بیو پاک شد.",
        "edit_name_too_long": "⚠️ نام خیلی بلند است (حداکثر {limit} کاراکتر). کوتاه‌ترش را بفرست یا انصراف را بزن.",
        "edit_bio_too_long": "⚠️ بیو خیلی بلند است (حداکثر {limit} کاراکتر). کوتاه‌ترش را بفرست یا انصراف را بزن.",
        "edit_invalid_empty": "⚠️ خالی بود؛ یک متن بفرست یا انصراف را بزن.",
        "unknown_size": "نامشخص",
    },
    "ru": {
        "welcome": (
            "⬇️ Добро пожаловать в LoadingDown! 👋\n"
            "Просто пришлите ссылку на видео:\n"
            "▶️ YouTube  📸 Instagram  📘 Facebook  🌐 Веб\n\n"
            "🎬 Выберите качество или 🎵 только аудио (MP3) – видео играет прямо в Telegram.\n"
            "🆓 Бесплатный дневной лимит, который навсегда растёт с приглашёнными друзьями.\n"
            "👥 Кто придёт по вашей ссылке-приглашению, станет вашим контактом: вы видите видео друг друга, ставите 👍🏻/👎, добавляете в свой список или отправляете друг другу.\n"
            "👤 В профиле можно изменить имя и био; ваши видео – в 📥 «Мои загрузки»."
        ),
        "help": (
            "📖 Справка\n\n"
            "1. Пришлите ссылку на видео.\n"
            "2. Выберите качество или 🎵 только аудио (MP3).\n"
            "3. Следите за прогрессом скачивания и загрузки в том же сообщении.\n\n"
            "Другие возможности:\n"
            "• 🆓 Бесплатный дневной лимит, который навсегда растёт с приглашёнными друзьями (ссылка в /profile).\n"
            "• 👥 Контакты: кто придёт по вашей ссылке-приглашению, станет вашим контактом. В /contacts вы видите видео друг друга, ставите 👍🏻/👎, добавляете в свой список или отправляете друг другу.\n"
            "• 👤 /profile: статистика, имя и био. 📥 /downloads: ваш список.\n\n"
            "Примечания:\n"
            "• Приватные видео и видео, требующие входа в аккаунт, скачать нельзя.\n"
            "• Если скачивание не удалось, попробуйте ещё раз через минуту или выберите другое качество.\n"
            "• Команда /language меняет язык.\n"
            "• Команда /start начинает заново."
        ),
        "help_btn": "📖 Справка",
        "share_phone_btn": "📱 Поделиться номером",
        "share_phone_prompt": "Необязательно: нажмите кнопку ниже, чтобы поделиться номером телефона с ботом. 📱",
        "phone_saved": "Спасибо! Ваш номер сохранён. ✅",
        "phone_not_own": "Пожалуйста, делитесь только своим номером через кнопку. 🙂",
        "change_language_btn": "🌐 Сменить язык",
        "language_saved": "✅ Язык сохранён: Русский",
        "no_link": "Ссылку не нашёл 🙂 Пришлите ссылку на видео, например с YouTube, Instagram или Facebook.",
        "fetching_info": "🔎 Получаю информацию с {source}…",
        "video": "Видео",
        "audio": "Аудио",
        "duration_label": "⏱ Длительность: {duration}",
        "source_label": "🌐 Источник: {source}",
        "source_youtube": "YouTube",
        "source_instagram": "Instagram",
        "source_facebook": "Facebook",
        "source_generic": "интернет",
        "choose_quality": "Выберите нужное качество:",
        "quality_low": "144p • лёгкое",
        "quality_best": "⭐ Лучшее качество",
        "audio_only_btn": "🎵 Только аудио",
        "choose_audio_quality": "Выберите качество аудио:",
        "back_btn": "⬅️ Назад",
        "done_audio": "✅ Готово! Ваше аудио готово.",
        "stage_convert": "Конвертация",
        "error_drm": "😕 В этой попытке видео вернулось с защитой DRM и не скачалось.\nПопробуйте ещё раз через минуту; если снова не получится, выберите другое качество.",
        "error_login": "🔒 {source} требует вход в аккаунт для этой ссылки, или видео приватное.\nБез входа можно скачивать только публичные видео. Попробуйте другую ссылку.",
        "error_rejected": "😕 Источник временно отклонил запрос. Попробуйте ещё раз через минуту.",
        "error_not_found": "😕 По этой ссылке видео не найдено, или сайт не поддерживается.\nУбедитесь, что это прямая публичная ссылка на видео, и пришлите её снова.",
        "error_forbidden": "😕 Источник запретил доступ к этому видео. Попробуйте позже или с другим качеством.",
        "error_too_large": "😕 Это видео больше допустимого размера. Выберите качество ниже.",
        "error_network": "🌐 Соединение с источником прервалось. Попробуйте ещё раз через минуту.",
        "error_generic": "😕 Скачивание не удалось. Попробуйте ещё раз через минуту или выберите другое качество.",
        "done": "✅ Готово! Ваше видео готово.",
        "again_btn": "🔁 Скачать другое качество",
        "resend_link": "Пришлите ссылку ещё раз, и я покажу варианты качества 🙂",
        "invalid_request": "Недопустимый запрос.",
        "processing": "🎬 Обработка",
        "stage_info": "Информация",
        "stage_download": "Скачивание",
        "stage_prepare": "Подготовка",
        "stage_upload": "Загрузка",
        "stage_send": "Отправка",
        "of": "{done} из {total}",
        "speed_label": "Скорость: {speed}",
        "eta_label": "Осталось: {eta}",
        "elapsed_label": "Прошло: {elapsed}",
        "eta_seconds": "{s} секунд",
        "eta_minutes_seconds": "{m} минут и {s} секунд",
        "eta_hours_minutes": "{h} часов и {m} минут",
        "downloads_btn": "📥 Мои загрузки",
        "downloads_title": "📥 Ваши загрузки (сначала новые)\nНажмите на запись, чтобы получить её снова:",
        "downloads_empty": "📥 У вас пока нет загрузок. Пришлите ссылку на видео!",
        "prev_btn": "⬅️ Новые",
        "next_btn": "Старые ➡️",
        "resend_failed": "😕 Этот файл больше недоступен. Пришлите ссылку снова.",
        "cmd_start": "🚀 Запуск",
        "cmd_downloads": "📥 Мои загрузки",
        "cmd_language": "🌐 Изменить язык",
        "cmd_help": "📖 Справка",
        "daily_limit_reached": "🌙 Достигнут дневной лимит: {limit} загрузок. Завтра снова можно будет скачать {limit}!",
        "no_access": "🔒 Этот раздел только для администраторов.",
        "delete_all_btn": "🗑️ Удалить все",
        "delete_confirm": "🗑️ Удалить «{title}» из вашего списка загрузок?\nУдаляется только запись в вашем списке; файл останется доступен другим.",
        "delete_all_confirm": "🗑️ Действительно удалить весь ваш список загрузок?\nОчищается только ваш список; файлы останутся доступны другим.",
        "delete_yes_btn": "✅ Да, удалить",
        "delete_cancel_btn": "❌ Отмена",
        "deleted_done": "🗑️ Запись удалена.",
        "delete_all_done": "🗑️ Ваш список загрузок очищен.",
        "profile_btn": "👤 Мой профиль",
        "cmd_profile": "👤 Мой профиль и статистика",
        "cmd_admin": "👑 Панель администратора",
        "source_tiktok": "TikTok",
        "source_others": "Другие",
        "daily_file_limit_reached": "🌙 Достигнут дневной лимит: {limit} файлов. Завтра он сбросится, и можно будет скачивать снова! 📊 Ваш профиль: /profile",
        "daily_size_limit_reached": "🌙 Достигнут дневной лимит: {limit}. Завтра он сбросится, и можно будет скачивать снова! 📊 Ваш профиль: /profile",
        "daily_size_too_big": "📦 Это качество весит около {size}, а сегодня осталось только {remaining}. Выберите, пожалуйста, качество ниже. 🙂",
        "profile_member_since": "📅 Участник с {date}",
        "profile_language": "🌐 Язык: {language}",
        "profile_account_free": "🆓 Тип аккаунта: Бесплатный",
        "profile_account_admin": "👑 Тип аккаунта: Администратор",
        "profile_limit_line": "🔐 Дневной лимит: [ {size} / {files} файлов ]",
        "profile_limit_admin_line": "🔐 Дневной лимит: без ограничений ♾️",
        "profile_limit_custom_line": "🔐 Дневной лимит (специальный): [ {size} / {files} файлов ]",
        "profile_unlimited": "без ограничений ♾️",
        "profile_referral_line": "🎁 Ссылка для приглашений: {link}",
        "profile_friends_line": "👥 Приглашённых друзей: {count}",
        "profile_reward_line": "🎁 Бонус за приглашения (уровень {level}): +{files} файлов и +{size} — ещё {needed} друг(ей) до следующего уровня",
        "profile_reward_max_line": "🎁 Бонус за приглашения (уровень {level}): +{files} файлов и +{size} — максимальный бонус активен 🏆",
        "referral_limit_hint": "🎁 Приглашайте друзей, чтобы навсегда увеличить дневной лимит! Ваша ссылка — в /profile.",
        "referral_joined_notice": "🎉 Друг присоединился по вашей ссылке-приглашению! (Всего: {count})",
        "referral_level_up_notice": "🏆 Достигнут уровень {level}! Ваш дневной лимит теперь {files} файлов / {size}.",
        "profile_today_title": "☀️ Скачано сегодня:",
        "profile_alltime_title": "🌎 Скачано за всё время:",
        "profile_files_word": "файлов",
        "profile_remaining": "✨ Осталось сегодня: {files} файлов • {size}",
        "profile_limit_full_hint": "🌙 Дневной лимит исчерпан. Завтра он сбросится!",
        "profile_limit_near_hint": "⚠️ Вы близки к дневному лимиту.",
        "invite_btn": "🎁 Пригласить друзей",
        "refresh_btn": "🔄 Обновить",
        "invite_text": "⬇️ Скачивайте видео с YouTube, Instagram и других сайтов прямо в Telegram – бесплатно! Попробуйте: {link}",
        "contacts_btn": "👥 Мои контакты",
        "cmd_contacts": "👥 Мои контакты",
        "contacts_title": "👥 Ваши контакты ({count})\nКонтакты появляются из приглашений: кто присоединится по вашей ссылке, появится здесь, и вы сможете делиться видео прямо в боте.",
        "contacts_empty": "👥 У вас пока нет контактов.\nПригласите друзей по вашей личной ссылке; кто запустит бота по ней, станет вашим контактом, и вы сможете делиться видео в боте:\n{link}",
        "contact_inviter": "пригласил(а) вас",
        "contact_invited": "приглашён вами",
        "share_btn": "📤 Поделиться с контактом",
        "share_pick_title": "📤 Поделиться «{title}» с:",
        "share_no_contacts": "👥 У вас пока нет контактов, чтобы делиться.\nПригласите друзей по вашей ссылке; кто запустит бота по ней, станет вашим контактом:\n{link}",
        "share_received_line": "📤 {name} поделился(-лась) этим с вами",
        "share_done": "✅ Отправлено: {name}",
        "share_failed": "😕 Не удалось отправить: {name}. Возможно, этот человек заблокировал бота.",
        "share_limit": "🌙 Достигнут дневной лимит: {limit} отправок. Попробуйте завтра!",
        "share_not_contact": "🔒 Делиться можно только со своими контактами.",
        "my_videos_btn": "🎬 Мои видео",
        "contact_videos_btn": "🎬 Видео",
        "contact_profile_videos_count": "🎬 Видео/загрузок: {count}",
        "contact_not_allowed": "🔒 Можно смотреть только профили своих контактов.",
        "contacts_tap_hint": "Нажмите на контакт, чтобы увидеть его профиль и видео.",
        "profile_videos_title": "🎬 Видео: {name}\nНажмите на номер, чтобы открыть видео:",
        "profile_videos_empty": "🎬 У пользователя {name} пока нет видео.",
        "profile_from_line": "🎬 Из профиля: {name}",
        "profile_send_failed": "😕 Не удалось отправить этот файл.",
        "profile_limit": "🌙 Достигнут дневной лимит отправок из профилей: {limit}. Попробуйте завтра!",
        "add_to_list_btn": "➕ В мой список",
        "added_to_list": "✅ Добавлено в ваш список",
        "already_in_list": "ℹ️ Это уже есть в вашем списке",
        "like_notice": "👍🏻 {name} поставил(а) лайк вашему видео: {title}",
        "like_btn": "👍🏻 Лайк",
        "dislike_btn": "👎 Дизлайк",
        "get_video_btn": "▶️ Получить видео",
        "back_list_btn": "🔙 Назад к списку",
        "video_votes_line": "👍🏻 {likes} лайков • 👎 {dislikes} дизлайков • 👁 {views} просмотров",
        "delete_item_btn": "🗑️ Удалить",
        "profile_likes_line": "👍🏻 Получено лайков: {count}",
        "back_contacts_btn": "⬅️ Контакты",
        "back_profile_btn": "⬅️ Профиль",
        "edit_profile_btn": "✏️ Редактировать профиль",
        "edit_profile_title": "✏️ Редактировать профиль",
        "edit_profile_name_line": "👤 Отображаемое имя: {name}",
        "edit_profile_bio_line": "📝 Био: {bio}",
        "edit_profile_bio_empty": "📝 Био: —",
        "edit_name_btn": "👤 Изменить имя",
        "reset_name_btn": "↩️ Имя из Telegram",
        "edit_bio_btn": "📝 Изменить био",
        "delete_bio_btn": "🗑️ Удалить био",
        "edit_name_prompt": "👤 Отправьте новое отображаемое имя (макс. {limit} символов). Его будут видеть контакты.",
        "edit_bio_prompt": "📝 Отправьте новое био (макс. {limit} символов). Контакты увидят его в вашем профиле.",
        "edit_name_saved": "✅ Имя сохранено.",
        "edit_bio_saved": "✅ Био сохранено.",
        "edit_name_reset_done": "↩️ Снова будет показываться имя из Telegram.",
        "edit_bio_deleted": "🗑️ Био удалено.",
        "edit_name_too_long": "⚠️ Имя слишком длинное (макс. {limit} символов). Отправьте короче или отмените.",
        "edit_bio_too_long": "⚠️ Био слишком длинное (макс. {limit} символов). Отправьте короче или отмените.",
        "edit_invalid_empty": "⚠️ Было пусто. Отправьте текст или отмените.",
        "unknown_size": "неизвестно",
    },
    "ar": {
        "welcome": (
            "⬇️ مرحبًا بك في LoadingDown! 👋\n"
            "فقط أرسل رابط الفيديو:\n"
            "▶️ يوتيوب  📸 إنستغرام  📘 فيسبوك  🌐 الويب\n\n"
            "🎬 اختر الجودة أو 🎵 الصوت فقط (MP3)، ويعمل الفيديو داخل تيليجرام.\n"
            "🆓 حد يومي مجاني يكبر دائمًا كلما دعوت أصدقاء.\n"
            "👥 من ينضم برابط دعوتك يصبح من جهات اتصالك: ترون فيديوهات بعضكم، وتقيّمونها 👍🏻/👎، وتضيفونها إلى قائمتكم أو ترسلونها لبعضكم.\n"
            "👤 عدّل اسمك ونبذتك في ملفك الشخصي، وفيديوهاتك في 📥 تنزيلاتي."
        ),
        "help": (
            "📖 المساعدة\n\n"
            "١. أرسل رابط الفيديو.\n"
            "٢. اختر الجودة أو 🎵 الصوت فقط (MP3).\n"
            "٣. تابع تقدم التنزيل والرفع في نفس الرسالة.\n\n"
            "مزايا أخرى:\n"
            "• 🆓 حد يومي مجاني يكبر دائمًا كلما دعوت أصدقاء (رابط الدعوة في /profile).\n"
            "• 👥 جهات الاتصال: من ينضم برابط دعوتك يصبح من جهات اتصالك. في /contacts ترون فيديوهات بعضكم، وتقيّمونها 👍🏻/👎، وتضيفونها إلى قائمتكم أو ترسلونها لبعضكم.\n"
            "• 👤 /profile: الإحصائيات وتعديل الاسم والنبذة. 📥 /downloads: قائمتك.\n\n"
            "ملاحظات:\n"
            "• لا يمكن تنزيل الفيديوهات الخاصة أو التي تتطلب تسجيل الدخول.\n"
            "• إذا فشل التنزيل، حاول مرة أخرى بعد لحظات أو اختر جودة أخرى.\n"
            "• استخدم /language لتغيير اللغة.\n"
            "• استخدم /start للبدء من جديد."
        ),
        "help_btn": "📖 المساعدة",
        "share_phone_btn": "📱 مشاركة رقم الهاتف",
        "share_phone_prompt": "اختياري: اضغط الزر أدناه لمشاركة رقم هاتفك مع البوت. 📱",
        "phone_saved": "شكرًا! تم حفظ رقمك. ✅",
        "phone_not_own": "يرجى مشاركة رقمك الخاص فقط عبر الزر. 🙂",
        "change_language_btn": "🌐 تغيير اللغة",
        "language_saved": "✅ تم حفظ اللغة: العربية",
        "no_link": "لم أجد رابطًا 🙂 أرسل رابط فيديو، مثلًا من يوتيوب أو إنستغرام أو فيسبوك.",
        "fetching_info": "🔎 جارٍ جلب المعلومات من {source}…",
        "video": "فيديو",
        "audio": "ملف صوتي",
        "duration_label": "⏱ المدة: {duration}",
        "source_label": "🌐 المصدر: {source}",
        "source_youtube": "يوتيوب",
        "source_instagram": "إنستغرام",
        "source_facebook": "فيسبوك",
        "source_generic": "الإنترنت",
        "choose_quality": "اختر الجودة التي تريدها:",
        "quality_low": "144p • حجم صغير",
        "quality_best": "⭐ أفضل جودة",
        "audio_only_btn": "🎵 الصوت فقط",
        "choose_audio_quality": "اختر جودة الصوت:",
        "back_btn": "➡️ رجوع",
        "done_audio": "✅ تم! الملف الصوتي جاهز.",
        "stage_convert": "التحويل",
        "error_drm": "😕 عاد هذا الفيديو في هذه المحاولة محميًا بـ DRM ولم يتم تنزيله.\nحاول مرة أخرى بعد لحظات؛ وإذا لم ينجح، اختر جودة أخرى.",
        "error_login": "🔒 يطلب {source} تسجيل الدخول لهذا الرابط، أو أن الفيديو خاص.\nبدون تسجيل دخول يمكن تنزيل الفيديوهات العامة فقط. جرّب رابطًا آخر.",
        "error_rejected": "😕 رفض المصدر الطلب مؤقتًا. حاول مرة أخرى بعد لحظات.",
        "error_not_found": "😕 لم يتم العثور على فيديو في هذا الرابط، أو أن الموقع غير مدعوم.\nتأكد أن الرابط مباشر وعام، ثم أرسله مرة أخرى.",
        "error_forbidden": "😕 رفض المصدر الوصول إلى هذا الفيديو. حاول لاحقًا أو بجودة أخرى.",
        "error_too_large": "😕 حجم هذا الفيديو أكبر من الحد المسموح. اختر جودة أقل.",
        "error_network": "🌐 انقطع الاتصال بالمصدر. حاول مرة أخرى بعد لحظات.",
        "error_generic": "😕 فشل التنزيل. حاول مرة أخرى بعد لحظات أو اختر جودة أخرى.",
        "done": "✅ تم! الفيديو جاهز.",
        "again_btn": "🔁 تنزيل جودة أخرى",
        "resend_link": "أرسل الرابط مرة أخرى وسأعرض الجودات 🙂",
        "invalid_request": "طلب غير صالح.",
        "processing": "🎬 جارٍ المعالجة",
        "stage_info": "جلب المعلومات",
        "stage_download": "التنزيل",
        "stage_prepare": "التجهيز",
        "stage_upload": "الرفع",
        "stage_send": "الإرسال",
        "of": "{done} من {total}",
        "speed_label": "السرعة: {speed}",
        "eta_label": "الوقت المتبقي: {eta}",
        "elapsed_label": "الوقت المنقضي: {elapsed}",
        "eta_seconds": "{s} ثانية",
        "eta_minutes_seconds": "{m} دقيقة و{s} ثانية",
        "eta_hours_minutes": "{h} ساعة و{m} دقيقة",
        "downloads_btn": "📥 تنزيلاتي",
        "downloads_title": "📥 تنزيلاتك (الأحدث أولًا)\nاضغط على أي عنصر لاستلامه مرة أخرى:",
        "downloads_empty": "📥 ليس لديك تنزيلات بعد. أرسل لي رابط فيديو!",
        "prev_btn": "⬅️ الأحدث",
        "next_btn": "الأقدم ➡️",
        "resend_failed": "😕 لم يعد هذا الملف متاحًا. أرسل الرابط مرة أخرى.",
        "cmd_start": "🚀 بدء",
        "cmd_downloads": "📥 تنزيلاتي",
        "cmd_language": "🌐 تغيير اللغة",
        "cmd_help": "📖 المساعدة",
        "daily_limit_reached": "🌙 وصلت إلى حد اليوم: {limit} تنزيلًا. غدًا يمكنك تنزيل {limit} مرة أخرى!",
        "no_access": "🔒 هذا القسم للمشرفين فقط.",
        "delete_all_btn": "🗑️ حذف الكل",
        "delete_confirm": "🗑️ حذف «{title}» من قائمة تنزيلاتك؟\nيُحذف فقط من قائمتك؛ ويبقى الملف متاحًا للآخرين.",
        "delete_all_confirm": "🗑️ هل تريد حقًا حذف قائمة تنزيلاتك بالكامل؟\nتُمسح قائمتك فقط؛ وتبقى الملفات متاحة للآخرين.",
        "delete_yes_btn": "✅ نعم، احذف",
        "delete_cancel_btn": "❌ إلغاء",
        "deleted_done": "🗑️ تم حذف العنصر.",
        "delete_all_done": "🗑️ تم مسح قائمة تنزيلاتك.",
        "profile_btn": "👤 ملفي الشخصي",
        "cmd_profile": "👤 ملفي الشخصي وإحصائياتي",
        "cmd_admin": "👑 لوحة الإدارة",
        "source_tiktok": "تيك توك",
        "source_others": "أخرى",
        "daily_file_limit_reached": "🌙 وصلت إلى حد اليوم: {limit} ملفات. سيُعاد تعيينه غدًا ويمكنك التنزيل مجددًا! 📊 شاهد ملفك: /profile",
        "daily_size_limit_reached": "🌙 وصلت إلى حد اليوم: {limit}. سيُعاد تعيينه غدًا ويمكنك التنزيل مجددًا! 📊 شاهد ملفك: /profile",
        "daily_size_too_big": "📦 حجم هذه الجودة حوالي {size}، لكن تبقّى لك اليوم {remaining} فقط. اختر جودة أقل من فضلك. 🙂",
        "profile_member_since": "📅 عضو منذ {date}",
        "profile_language": "🌐 اللغة: {language}",
        "profile_account_free": "🆓 نوع الحساب: مجاني",
        "profile_account_admin": "👑 نوع الحساب: مشرف",
        "profile_limit_line": "🔐 الحد اليومي: [ {size} / {files} ملفات ]",
        "profile_limit_admin_line": "🔐 الحد اليومي: غير محدود ♾️",
        "profile_limit_custom_line": "🔐 الحد اليومي (الخاص بك): [ {size} / {files} ملفات ]",
        "profile_unlimited": "غير محدود ♾️",
        "profile_referral_line": "🎁 رابط الدعوة: {link}",
        "profile_friends_line": "👥 الأصدقاء المدعوون: {count}",
        "profile_reward_line": "🎁 مكافأة الدعوة (المستوى {level}): +{files} ملفات و+{size} — {needed} صديق آخر حتى المستوى التالي",
        "profile_reward_max_line": "🎁 مكافأة الدعوة (المستوى {level}): +{files} ملفات و+{size} — المكافأة القصوى مفعّلة 🏆",
        "referral_limit_hint": "🎁 ادعُ أصدقاءك لرفع حدك اليومي بشكل دائم! رابط دعوتك في /profile.",
        "referral_joined_notice": "🎉 انضم صديق عبر رابط دعوتك! (المجموع: {count})",
        "referral_level_up_notice": "🏆 وصلت إلى المستوى {level}! حدك اليومي الآن {files} ملفات / {size}.",
        "profile_today_title": "☀️ تنزيلات اليوم:",
        "profile_alltime_title": "🌎 التنزيلات الكلية:",
        "profile_files_word": "ملفات",
        "profile_remaining": "✨ المتبقي اليوم: {files} ملفات • {size}",
        "profile_limit_full_hint": "🌙 امتلأ حد اليوم؛ سيُعاد تعيينه غدًا!",
        "profile_limit_near_hint": "⚠️ أنت قريب من حد اليوم.",
        "invite_btn": "🎁 دعوة الأصدقاء",
        "refresh_btn": "🔄 تحديث",
        "invite_text": "⬇️ نزّل فيديوهات يوتيوب وإنستغرام وغيرها مباشرة في تيليجرام – مجانًا! جرّبه: {link}",
        "contacts_btn": "👥 جهات اتصالي",
        "cmd_contacts": "👥 جهات اتصالي",
        "contacts_title": "👥 جهات اتصالك ({count})\nتأتي جهات الاتصال من الدعوات: كل من ينضم عبر رابطك يظهر هنا، ويمكنك مشاركة الفيديوهات معه داخل البوت مباشرة.",
        "contacts_empty": "👥 ليس لديك جهات اتصال بعد.\nادعُ أصدقاءك برابطك الشخصي؛ كل من يبدأ عبره يصبح جهة اتصال لديك ويمكنكما مشاركة الفيديوهات داخل البوت:\n{link}",
        "contact_inviter": "دعاك",
        "contact_invited": "دعوته أنت",
        "share_btn": "📤 مشاركة مع جهة اتصال",
        "share_pick_title": "📤 مشاركة «{title}» مع:",
        "share_no_contacts": "👥 ليس لديك جهات اتصال للمشاركة بعد.\nادعُ أصدقاءك برابطك؛ كل من يبدأ عبره يصبح جهة اتصال لديك:\n{link}",
        "share_received_line": "📤 شارك {name} هذا معك",
        "share_done": "✅ تم الإرسال إلى {name}",
        "share_failed": "😕 فشل الإرسال إلى {name}؛ ربما حظر البوت.",
        "share_limit": "🌙 وصلت إلى حد المشاركة اليوم: {limit} مرة. حاول غدًا!",
        "share_not_contact": "🔒 يمكنك المشاركة مع جهات اتصالك فقط.",
        "my_videos_btn": "🎬 فيديوهاتي",
        "contact_videos_btn": "🎬 فيديوهاته",
        "contact_profile_videos_count": "🎬 الفيديوهات/التنزيلات: {count}",
        "contact_not_allowed": "🔒 يمكنك رؤية ملفات جهات اتصالك فقط.",
        "contacts_tap_hint": "اضغط على جهة اتصال لرؤية ملفها وفيديوهاتها.",
        "profile_videos_title": "🎬 فيديوهات {name}\nاضغط على رقم الفيديو لفتحه:",
        "profile_videos_empty": "🎬 ليس لدى {name} فيديوهات بعد.",
        "profile_from_line": "🎬 من ملف {name}",
        "profile_send_failed": "😕 تعذّر إرسال هذا الملف.",
        "profile_limit": "🌙 وصلت إلى حد الإرسال من الملفات اليوم: {limit} مرة. حاول غدًا!",
        "add_to_list_btn": "➕ أضف إلى قائمتي",
        "added_to_list": "✅ أُضيف إلى قائمتك",
        "already_in_list": "ℹ️ هذا موجود في قائمتك بالفعل",
        "like_notice": "👍🏻 أعجب {name} بفيديوك: {title}",
        "like_btn": "👍🏻 إعجاب",
        "dislike_btn": "👎 عدم إعجاب",
        "get_video_btn": "▶️ استلام الفيديو",
        "back_list_btn": "🔙 العودة إلى القائمة",
        "video_votes_line": "👍🏻 {likes} إعجاب • 👎 {dislikes} عدم إعجاب • 👁 {views} مشاهدة",
        "delete_item_btn": "🗑️ حذف",
        "profile_likes_line": "👍🏻 الإعجابات المستلمة: {count}",
        "back_contacts_btn": "⬅️ جهات الاتصال",
        "back_profile_btn": "⬅️ الملف الشخصي",
        "edit_profile_btn": "✏️ تعديل الملف الشخصي",
        "edit_profile_title": "✏️ تعديل الملف الشخصي",
        "edit_profile_name_line": "👤 اسم العرض: {name}",
        "edit_profile_bio_line": "📝 النبذة: {bio}",
        "edit_profile_bio_empty": "📝 النبذة: —",
        "edit_name_btn": "👤 تغيير اسم العرض",
        "reset_name_btn": "↩️ استخدام اسم تيليجرام",
        "edit_bio_btn": "📝 تغيير النبذة",
        "delete_bio_btn": "🗑️ حذف النبذة",
        "edit_name_prompt": "👤 أرسل اسم العرض الجديد (بحد أقصى {limit} حرفًا). ستراه جهات اتصالك.",
        "edit_bio_prompt": "📝 أرسل نبذتك الجديدة (بحد أقصى {limit} حرفًا). ستظهر لجهات اتصالك في ملفك.",
        "edit_name_saved": "✅ تم حفظ اسم العرض.",
        "edit_bio_saved": "✅ تم حفظ النبذة.",
        "edit_name_reset_done": "↩️ سيظهر اسم تيليجرام من جديد.",
        "edit_bio_deleted": "🗑️ تم حذف النبذة.",
        "edit_name_too_long": "⚠️ الاسم طويل جدًا (بحد أقصى {limit} حرفًا). أرسل اسمًا أقصر أو ألغِ.",
        "edit_bio_too_long": "⚠️ النبذة طويلة جدًا (بحد أقصى {limit} حرفًا). أرسل نبذة أقصر أو ألغِ.",
        "edit_invalid_empty": "⚠️ كان فارغًا. أرسل نصًا أو ألغِ.",
        "unknown_size": "غير معروف",
    },
}


def t(lang: str, key: str, **kwargs) -> str:
    """Translate key into lang, falling back to English, then the key."""
    text = TRANSLATIONS.get(lang, {}).get(key)
    if text is None:
        text = TRANSLATIONS[DEFAULT_LANGUAGE].get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError):
            return text
    return text


def source_label(lang: str, source: str) -> str:
    return t(lang, f"source_{source}" if f"source_{source}" in TRANSLATIONS[DEFAULT_LANGUAGE]
             else "source_generic")


def guess_language(language_code: str | None) -> str:
    """Guess from Telegram language_code; English if not one of the five."""
    if language_code:
        code = language_code.lower().replace("_", "-").split("-")[0]
        if code in LANGUAGES:
            return code
    return DEFAULT_LANGUAGE


class LanguageStore:
    """Per-user language choice persisted to data/languages.json."""

    def __init__(self, data_dir: Path):
        self.path = data_dir / "languages.json"
        self._choices: dict[str, str] = {}
        try:
            if self.path.exists():
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._choices = {
                        str(uid): lang for uid, lang in loaded.items()
                        if lang in LANGUAGES
                    }
        except Exception:
            logger.exception("could not load languages.json")

    def get(self, user_id: int) -> str | None:
        """Chosen language, or None if the user has not chosen yet."""
        return self._choices.get(str(user_id))

    def set(self, user_id: int, lang: str) -> None:
        if lang not in LANGUAGES:
            return
        self._choices[str(user_id)] = lang
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self._choices, ensure_ascii=False), encoding="utf-8"
            )
        except Exception:
            logger.exception("could not save languages.json")

    def resolve(self, user_id: int, language_code: str | None = None) -> str:
        """Chosen language, else a guess from Telegram, else English."""
        return self.get(user_id) or guess_language(language_code)
