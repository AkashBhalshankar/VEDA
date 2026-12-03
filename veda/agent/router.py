"""Rule-based intent router: common commands are answered without calling the (slow, CPU-only) LLM."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from veda.tools import apps, desktop, fileops, sites
from veda.tools import convert as conv


@dataclass
class Intent:
    name: str
    args: dict = field(default_factory=dict)


_I = re.IGNORECASE
# Order matters: first match wins.
_STOP_TEACHING = re.compile(r"\b(stop|finish|end|done|save)\b.*\brecording\b", re.I)
_RULES: list[tuple[str, re.Pattern]] = [
    ("undo", re.compile(r"^\W*(please\s+)?(undo|revert|restore)\b(?!.*\bcheckpoint\b)", _I)),
    ("confirm_again", re.compile(r"\bconfirm again\b|\byes,?\s+really\b|\bi'?m sure\b", _I)),
    ("confirm", re.compile(r"^\W*(yes|yeah|yep|ok(ay)?|sure|go ahead|do it|confirm(ed)?|approve[d]?)\b", _I)),
    ("history_clear", re.compile(
        r"\b(clear|delete|erase|forget|wipe)\b.*\b(our |my |the |all )?(conversations?|chats?|chat history|talks)\b|"
        r"\bforget (what we|everything we) (said|talked)\b", _I)),
    ("history_recall", re.compile(
        r"\b(last|previous|earlier|recent)\b.*\b(conversation|chat|talk)\b|\bwhat did (we|i|you)\b.*\b(talk|say|ask|discuss|tell|said)\b|"  # noqa: E501
        r"\b(conversation|chat) history\b|\bwhat have we (talked|discussed)\b|\bwhat were we (talking|discussing)\b|"
        r"\bwhat was (my|our) (last|previous)\b", _I)),
    ("apps_installed", re.compile(r"\b(installed|which|what|list)\b.*\b(apps|programs|software|applications)\b.*\binstalled\b|\binstalled (apps|programs|software|applications)\b", _I)),  # noqa: E501
    ("apps_running", re.compile(r"\b(what|which|list|show)\b.*\b(apps|programs|applications|windows)\b.*\b(open|running)\b|\bwhat'?s open\b", _I)),  # noqa: E501
    ("app_close", re.compile(r"\b(close|quit|exit|shut down|shut)\b.*" + fileops.PROC_RE, _I)),
    ("file_delete", re.compile(r"\b(delete|remove|trash|erase)\b.*\b(file|document|pdf|screenshot|photo|picture)s?\b|\b(delete|remove|trash)\b.*\w+\.(pdf|docx?|xlsx?|pptx?|txt|csv|png|jpe?g|mp4|zip)\b", _I)),  # noqa: E501
    ("file_rename", re.compile(r"\brename\b.*\b(to|as)\b", _I)),
    ("file_move", re.compile(r"\bmove\b.*\b(file|document|pdf|screenshot|photo|picture)s?\b.*\b(to|into)\b|\bmove\b.*\w+\.(pdf|docx?|xlsx?|pptx?|txt|csv|png|jpe?g|mp4|zip)\b.*\b(to|into)\b", _I)),  # noqa: E501
    ("file_copy", re.compile(r"\bcopy\b(?!.*\b(clipboard|text|this|that)\b).*\b(file|document|pdf|photo|picture)s?\b.*\bto\b|\bcopy\b.*\w+\.(pdf|docx?|xlsx?|pptx?|txt|csv|png|jpe?g|mp4|zip)\b.*\bto\b", _I)),  # noqa: E501
    ("file_edit", re.compile(r"\b(add|append|write|put|type)\b.+\b(to|into|in|at the end of)\b.+(\b(file|document|notes?)\b|\w+\.(txt|md|csv|json|py|log)\b)|\b(replace|overwrite)\b.*\b(text|content|contents)\b.*\b(in|of)\b", _I)),  # noqa: E501
    ("folder_create", re.compile(r"\b(create|make|add|new)\b.*\b(a |an |the )?(new )?(folder|directory)\b", _I)),
    ("file_create", re.compile(r"\b(create|make|write|save)\b.*\b(a |an |the )?(new )?(text |notes? )?(file|document)\b|\b(create|make)\b.*\w+\.(txt|md|csv|json|py)\b", _I)),  # noqa: E501
    ("file_list", re.compile(r"\bwhat'?s (in|inside)\b.*\b(folder|directory|downloads|documents|desktop|pictures|videos|music)\b|\b(list|show)\b.*\b(files|contents)\b.*\b(in|of)\b|\bwhat files\b.*\b(in|on)\b", _I)),  # noqa: E501
    ("file_open", re.compile(r"\bopen\b.*\.(pdf|docx?|xlsx?|pptx?|txt|md|csv|png|jpe?g|gif|mp3|mp4|mkv|zip|py|json|html?)\b|\bopen\b.*\b(file|folder|directory|document|spreadsheet|presentation|resume|cv)\b", _I)),  # noqa: E501
    ("file_read", re.compile(r"\b(read|summari[sz]e|explain|what'?s in|what is in)\b.*(\b(file|document|pdf|doc|docx|spreadsheet|resume|cv)\b|\.(pdf|docx?|txt|md|csv|json|py|log)\b)", _I)),  # noqa: E501
    ("weather", re.compile(
        r"\bweather\b|\bforecast\b|\b(is it|will it|going to) (be )?(rain|rainy|raining|snow|snowing|hot|cold|sunny|cloudy)\b|"  # noqa: E501
        r"\bhow (hot|cold) is it\b|\btemperature (outside|today|now)\b", _I)),
    ("open_site", re.compile(
        r"\b(open|launch|go to|visit|show|play|search|look up|look for|find|watch|check|get)\b.*" + sites.SITE_RE +
        r"|\b(directions?|navigate|route) to\b", _I)),
    ("voice_switch", re.compile(
        r"^(?!.*\b(note|remind|reminder|recorder|recording|todo|message|memo)\b)(?:.*\b(change|switch|swap|use|set|make|give me|talk|speak|try)\b.*\bvoice\b)|\b(female|male|woman|man|girl|boy) voice\b|"  # noqa: E501
        r"\b(another|different|other|new) voice\b|\bwhat voices\b|\bvoices (do you|can you)\b|"
        r"\b(speak|talk|sound) like a (woman|man|girl|boy|lady|guy)\b", _I)),
    ("desktop", re.compile(r".")),
    ("open_app", re.compile(
        r"^(?!.*\b(project|remind|reminder|note that)\b).*\b(open|launch|start|run|bring up|fire up|turn on|switch on)\b.*" + apps.APP_RE, _I)),  # noqa: E501
    ("smalltalk:greeting", re.compile(
        r"^\W*(hi|hello|hey|hai|yo|namaste|namaskaram|good (afternoon|evening))\W*(there|veda)?\W*$", _I)),
    ("smalltalk:how_are_you", re.compile(
        r"\bhow (are|r) (you|u)\b|\bhow'?re you\b|^\W*what'?s up\W*(veda)?\W*$|\bhow'?s it going\b"
        r"|\bhow is it going\b", _I)),
    ("smalltalk:who", re.compile(r"\bwho are you\b|\bwhat('?s| is) your name\b", _I)),
    # the HUD: "show me the system screen", "go home" (only with a screen word, so "show my todos" stays a to-do list)
    ("ui_show", re.compile(
        r"\b(show|open|go to|switch to|take me to|bring up|display|pull up)\b[^.?!]{0,30}\b(screen|panel|page|tab|"
        r"dashboard|overview)\b|\bgo (back )?(to )?home( screen)?\b", _I)),
    # the friend side: how VEDA talks, jokes, wisdom, pep talks (before "talk to me" is taken as keep-listening)
    ("persona_switch", re.compile(
        r"\b(talk|speak|chat|behave|act|switch|go back|go)\b[^.?!]{0,25}\b(like|as|more|to|into|back to)\b[^.?!]{0,12}"
        r"\b(friend|buddy|mate|pal|jarvis|butler|formal|casual|funny)\b|\b(friend|buddy|jarvis|formal|funny)\s+mode\b|"
        r"\bbe (my )?(friend|buddy|funny|formal|jarvis)\b", _I)),
    ("fun_joke", re.compile(
        r"\b(jokes?|pun|funny story|make me laugh|crack me up|cheer me up|something funny|make me smile)\b", _I)),
    ("fun_wisdom", re.compile(
        r"\b(words? of wisdom|some wisdom|wise (words?|thought|saying)|proverb|inspirational quote|a quote|"
        r"life lesson|something (wise|deep|profound)|thought for the day)\b", _I)),
    ("fun_motivate", re.compile(
        r"\b(motivate me|motivation|pump me up|inspire me|pep talk|encourage me|i need a push)\b", _I)),
    ("smalltalk:keep_listening", re.compile(
        r"\b(keep listening|stay awake|stay with me|let'?s (talk|chat)|talk to me|keep talking|listen to me|"
        r"conversation mode)\b", _I)),
    ("smalltalk:mute", re.compile(
        r"\bmute (yourself|your mic|the mic|the microphone|the assistant)\b|^\W*(please )?mute( now)?(\W+veda)?\W*$|"
        r"\bgo (on )?mute\b|\bturn (off|the mic off) (the )?(mic|microphone)\b", _I)),
    ("smalltalk:thanks", re.compile(r"^\W*(thanks|thank you|thx|thank u)\b(\W+(veda|so much|a lot))*\W*$", _I)),
    ("smalltalk:bye", re.compile(
        r"^\W*(bye|good ?bye|see you|good night|that'?s all|thanks?,? that'?s all|go to sleep|sleep now|"
        r"stop listening)\b(\W+veda)?\W*$", _I)),
    ("smalltalk:feeling", re.compile(r"\bi'?m (so |very |really )?(tired|bored|sad|stressed|exhausted|sleepy)\b", _I)),
    # reminders, notes, to-dos, focus timer: before "cancel", so "cancel reminder 3" / "stop the pomodoro" work
    ("snooze_reminder", re.compile(r"\bsnooze\b|\bremind me again\b", _I)),
    ("cancel_reminder", re.compile(r"\b(cancel|delete|remove|clear|forget)\b.*\b(reminders?|alarms?)\b", _I)),
    ("list_reminders", re.compile(
        r"\b(what|show|list|any|read|tell)\b.*\b(reminders?|alarms?)\b|\bmy (reminders|alarms)\b|"
        r"\bwhat do i have to remember\b", _I)),
    ("set_reminder", re.compile(
        r"\bremind me\b|\bset (a |an |the )?(reminder|alarm|timer)\b|\bwake me up\b|^\W*(timer|reminder)\b|"
        r"\bstart (a |the )?timer\b", _I)),
    # web and research (before file search, so "search the web for X" and "research X" are not file lookups)
    ("research_stop", re.compile(r"\b(stop|cancel|abort|end)\b.*\b(research|the report)\b", _I)),
    ("research_reports", re.compile(
        r"\b(show|list|open|where (is|are))\b.*\b(research )?reports?\b|\bmy (research )?reports\b", _I)),
    ("research_status", re.compile(
        r"\bresearch\b.*\b(status|progress|done|ready|finished)\b|\b(is|how'?s) (the|my) (research|report)\b", _I)),
    ("research", re.compile(
        r"^\W*(please\s+|can you\s+|could you\s+)*(do |run |start |give me |find me |prepare |write )?(a |an |some )?"
        r"(deep[- ]dive |market |detailed |quick )?(research|investigate|ground ?work)\b|"
        r"\b(startup|business|side hustle|saas|app) ideas?\b.*\b(for|in|about|around|on)\b|"
        r"^\W*(give me|suggest|find me|brainstorm|what are)\b.*\b(startup|business) ideas?\b|"
        r"\bmarket research\b|\bdeep dive (on|into)\b", _I)),
    ("read_page", re.compile(r"https?://\S+", _I)),
    ("web_search", re.compile(
        r"\b(search|google|look ?up|find)\b.*\b(the )?(web|internet|online|google)\b|^\W*google\b|"
        r"^\W*(web search|search online)\b|\blatest news (on|about)\b|\bwhat'?s the latest (news )?(on|about)\b", _I)),
    # automation: taught routines (macros), scheduled routines, Windows security, modes, plugins
    ("macro_stop", re.compile(r"\b(stop|finish|end|done|save)\b.*\brecording\b|^\W*that'?s (it|the routine|all the steps)\W*$",  # noqa: E501
                              _I)),
    ("macro_record", re.compile(
        r"\b(teach|train)\b.*\b(routine|macro)\b|\b(start|begin)\b.*\brecord(ing)?\b.*\b(routine|macro)\b|"
        r"\brecord (a |the |new )?(macro|routine)\b", _I)),
    ("macro_list", re.compile(r"\b(list|show|what)\b.*\b(macros|taught routines|learned routines)\b|\bmy macros\b", _I)),  # noqa: E501
    ("macro_delete", re.compile(r"\b(delete|remove|forget)\b.*\b(macro|taught routine)\b", _I)),
    ("macro_run", re.compile(
        r"^\W*(please\s+)?(run|play|replay|do|start)\b.*\b(macro|routine)\b|\b(run|play|replay)\b.*\bmy\b.*\b(routine|macro)\b",  # noqa: E501
        _I)),
    ("routine_set", re.compile(
        r"\b(turn|switch)\s+(on|off)\b.*\b(briefing|nightly|weekly report|cleanup check)\b|"
        r"\b(disable|enable|set|change|move|skip)\b.*\b(morning briefing|nightly cleanup|weekly report|briefing)\b", _I)),  # noqa: E501
    ("routines_status", re.compile(
        r"\b(scheduled|automatic|daily) routines\b|\bwhat('s| is) scheduled\b|\broutine status\b", _I)),
    ("routine_weekly", re.compile(r"\bweekly report\b|\breport for (the|this) week\b|\bweek in review\b", _I)),
    ("good_morning", re.compile(r"^\W*(good morning|morning)\b(\W+(veda|sir))*\W*$|\bstart my day\b", _I)),
    ("routine_briefing", re.compile(
        r"\bbriefing\b|\bbrief me\b|\bwhat'?s (on )?(my|the) (day|agenda|schedule)\b|\bplan (for )?(my |the )?day\b", _I)),  # noqa: E501
    ("defender_scan", re.compile(
        r"\b(run|start|do|launch)\b.*\b(defender|virus|malware|antivirus)\b.*\bscan\b|\bscan\b.*\b(for )?(viruses|malware)\b|"  # noqa: E501
        r"\bvirus scan\b|\bdefender scan\b", _I)),
    ("defender_status", re.compile(
        r"\b(defender|antivirus|virus protection|windows security)\b|\bis (my )?(pc|computer|laptop) (safe|protected|secure)\b|"  # noqa: E501
        r"\bam i protected\b", _I)),
    ("update_check", re.compile(
        r"\b(check|any|are there|pending|available)\b.*\b(windows )?updates?\b|\bwindows update\b|"
        r"\bis windows up to date\b", _I)),
    ("modes_list", re.compile(r"\b(list|show|what)\b.*\bmodes\b|\bmy modes\b", _I)),
    ("mode_off", re.compile(
        r"\b(exit|leave|end|stop|turn off|disable)\b.*\b(?!focus)\w+ mode\b|\bmode off\b|^\W*normal mode\b", _I)),
    ("mode_switch", re.compile(
        r"^\W*(please\s+)?(switch to|switch into|go (in)?to|enter|start|activate|enable|turn on|begin)\b.*\bmode\b|"
        r"^\W*(?!focus\b)[\w-]+( [\w-]+)? mode( on| please)?\W*$", _I)),
    ("plugins_list", re.compile(r"\b(list|show|what)\b.*\bplugins?\b|\bmy plugins\b", _I)),
    ("telegram_status", re.compile(r"\btelegram\b", _I)),
    # developer mode
    ("dev_restore", re.compile(r"\b(restore|revert|roll ?back|go back to|undo)\b.*\bcheckpoint\b", _I)),
    ("dev_checkpoint", re.compile(
        r"\b(make|create|save|take|set|add)\b.*\bcheckpoint\b|\bcheckpoint (my|the|this)\b|^\W*checkpoint\b", _I)),
    ("dev_commit", re.compile(r"^\W*(please\s+)?(git )?commit\b|\bcommit (my|the|these|all)\b|\bgit commit\b", _I)),
    ("dev_push", re.compile(r"\bgit push\b|\bpush (my|the) (changes|commits|code|work)\b|"
        r"^\W*(please\s+)?push(\s+(it|them|that|this|now))?\W*$", _I)),
    ("dev_tests", re.compile(
        r"\brun (the |my |all )?(unit )?(tests?|test suite)\b|\btest (my|the) (project|code|app)\b|"
        r"\bare (the|my) tests (passing|green|ok)\b|^\W*(please\s+)?(run )?tests?\W*$", _I)),
    ("dev_explain", re.compile(
        r"\bexplain\b.*\b(error|exception|traceback|failure|stack ?trace)\b|\bwhat does (this|that|the) error mean\b|"
        r"\bwhy did (it|the tests?|that|the build|the run) fail\b|\b(fix|debug) (this|that|the) error\b", _I)),
    ("dev_status", re.compile(
        r"\bgit status\b|\bwhat('s| has| have)? changed\b|\buncommitted\b|\bmy changes\b|\bwhat did i change\b", _I)),
    ("dev_standup", re.compile(
        r"\bstand ?up\b|\bwhat did i (do|work on|commit|ship)\b|\bprogress (summary|report)\b|\bdaily summary\b", _I)),
    ("dev_readme", re.compile(r"\b(generate|write|draft|make|create)\b.*\breadme\b", _I)),
    ("dev_add_project", re.compile(
        r"\b(add|register|track)\b.*\b(project|repo|repository)\b|\bregister this (project|repo)\b", _I)),
    ("dev_projects", re.compile(
        r"\b(list|show|what are)\b.*\b(my )?(projects|repos|repositories)\b|\bmy projects\b", _I)),
    ("dev_switch_project", re.compile(
        r"\b(switch to|work on|activate|go to|open)\b.*\b(project|repo)\b|\bopen\b.*\b(vs ?code|visual studio code)\b",
        _I)),
    ("dev_remember", re.compile(
        r"\bremember\b.*\b(project|repo)\b|\b(project|repo) (note|decision)\b|^\W*decision\s*:", _I)),
    ("dev_project_info", re.compile(
        r"\bwhat do you know about\b.*\b(project|repo)\b|\btell me about (my |the )?(project|repo)\b|"
        r"\b(project|repo) (info|details|summary)\b", _I)),
    ("models_benchmark", re.compile(
        r"\bbenchmark\b|\bwhich model is (the )?fastest\b|\bhow fast (are|is) (my|the) (local )?models?\b", _I)),
    ("models_switch", re.compile(r"\b(switch|change|use|set)\b.*\b(model|brain)\b", _I)),
    ("models_pull", re.compile(r"\b(pull|download|install)\b.*\bmodel\b", _I)),
    ("models_list", re.compile(r"\b(list|show|what)\b.*\b(ollama |local |installed )?models\b|\bwhich models\b", _I)),
    ("dev_assist", re.compile(r"\b(ask|tell|have)\b.*\b(claude|coding assistant|copilot)\b", _I)),
    # clipboard, screen, downloads organizer
    ("clip_assist", re.compile(
        r"\b(summari[sz]e|translate|fix|correct|proofread|improve|rewrite|explain|shorten)\b.*"
        r"\b(what i (just )?copied|(my |the )?clipboard|(the )?(text|thing) i (just )?copied|copied (text|content))\b", _I)),  # noqa: E501
    ("explain_screen", re.compile(
        r"\b(explain|describe|summari[sz]e|what'?s (this|that) error|what does this (error|say|mean))\b.*"
        r"\b(my |the |this )?(screen|error|window|page)\b|\bwhat am i (looking at|seeing)\b|\bhelp me with (this|my) screen\b", _I)),  # noqa: E501
    ("clipboard_clear", re.compile(r"\b(clear|delete|forget|erase|wipe)\b.*\bclipboard\b", _I)),
    ("clipboard_copy", re.compile(
        r"\b(copy|put|paste)\b.*\b(item|number|again|back|one)\b.*\b(clipboard|again|back)\b|"
        r"\b(copy|put)\b.*\b(that|it|item \d+)\b.*\b(again|back)\b|"
        r"\bpaste\b.*\b(last|previous|second|third|\d+)\b", _I)),
    ("clipboard_history", re.compile(
        r"\bclipboard( history)?\b|\bwhat did i (just )?copy\b|\bwhat have i copied\b|\brecently copied\b", _I)),
    ("read_screen", re.compile(
        r"\b(read|ocr|scan|capture|grab)\b.*\b(my |the )?(screen|screenshot|display)\b|"
        r"\bwhat'?s on (my |the )?screen\b|\bwhat does (my |the )?screen say\b|"
        r"\bcopy (the )?text (from|on) (my |the )?screen\b", _I)),
    ("organize_downloads", re.compile(
        r"\b(organi[sz]e|sort|tidy|arrange|clean up|group)\b.*\bdownloads?\b|"
        r"\bdownloads?\b.*\b(organi[sz]e|sort|tidy)\b", _I)),
    ("convert_units", re.compile(
        r"\bconvert\b|\bhow many\b.+\b(in|per|to)\b|\d\s*[a-z°/²]+\s+(to|in|into)\s+[a-z°/²]+", _I)),
    ("calculate", re.compile(
        r"^\W*(please\s+)?(can you\s+)?(calculate|compute|work out|evaluate|what is|what's|whats|how much is|solve)\b"
        r"|^\W*[\d(][\d\s.,+\-*/%()^x×÷]*[\d)]\W*$|\bpercent of\b|\d+\s*%\s*of\b", _I)),
    # study plan (before the preparation tracker, which also answers "study plan")
    ("dictation_stop", re.compile(r"\b(stop|end|finish|exit)\b.*\bdictat\w*", _I)),
    ("dictation_start", re.compile(r"\b(start|begin|enable|turn on|switch on)\b.*\bdictat\w*|^\W*dictate\b|\bdictation mode\b", _I)),  # noqa: E501
    ("study_quiz", re.compile(
        r"\b(quiz|test|examine)\s+me\b|\bask me (a |another |some )?(question|quiz)|\bnext question\b|^\W*quiz\W*$", _I)),  # noqa: E501
    ("study_answer", re.compile(r"^\W*(my answer is|the answer is|answer is|answer\b(?=\s*[:,-])|i think (it'?s|it is|the answer is))", _I)),  # noqa: E501
    ("study_reveal", re.compile(r"\b(i give up|give up|tell me the answer|what'?s the answer|show (me )?the answer|reveal the answer)\b", _I)),  # noqa: E501
    ("study_score", re.compile(r"\bquiz (score|stats|results|progress)\b|\bhow (am i|did i) (doing|do) (in|on|with) (the )?quiz|\bwhat should i revise\b", _I)),  # noqa: E501
    ("study_missed", re.compile(
        r"\b(what|which)\b.*\b(did i|have i|i have|i'?ve)\b.*\b(miss|missed|skipped|behind|left over|pending)\b|"
        r"\b(missed|pending|skipped|previous|earlier|old) (study )?(topics|tasks)\b|\bcatch up\b.*\b(study|plan)\b|"
        r"\bam i behind\b", _I)),
    ("study_topic_add", re.compile(
        r"\badd\b.*\bstudy (topics?|subjects?)\b|\b(add|create)\b.*\bto my study (plan|topics|list)\b|"
        r"\bnew study (topic|subject)\b", _I)),
    ("study_topic_remove", re.compile(
        r"\b(remove|delete|drop|forget)\b.*\bstudy (topics?|subjects?)\b|\b(remove|delete|drop)\b.*\bfrom my study "
        r"(topics|plan|list)\b", _I)),
    ("study_topics", re.compile(r"\b(my|the|all) study (topics|subjects)\b|\bwhat (topics|subjects) do i have\b", _I)),
    ("study_plans", re.compile(
        r"\b(list|show|which|what|how many)\b.*\bstudy plans\b|\bmy study plans\b", _I)),
    ("study_switch", re.compile(r"\b(switch|change|use|swap)\b.*\b(plan|study plan)\b", _I)),
    ("study_done", re.compile(
        r"\b(mark|tick|check)\b.*\b(study|session|current task|this task|that task)\b.*\b(done|complete[d]?|finished)\b|"  # noqa: E501
        r"\b(i('ve| have)?|we)\s+(finished|completed|done)\b.*\b(study|session|this task|that task|the task)\b|"
        r"\bstudy (task |session )?(is )?(done|complete[d]?)\b|\b(task|session) (done|complete[d]?)\b", _I)),
    ("study_start", re.compile(
        r"\b(start|begin|resume|continue)\b.*\b(studying|study session|my study|the study|study plan|revision)\b(?!.*\bmode\b)|"  # noqa: E501
        r"\b(let'?s|time to|ready to|i want to|i'?m going to)\b.*\bstudy(ing)?\b(?!.*\bmode\b)|"
        r"\bstart (the |my )?(next )?study (task|slot)\b", _I)),
    ("study_status", re.compile(
        r"\bstudy (plan )?(progress|status)\b|\bhow('s| is| am)\b.*\b(my )?study(ing)?( plan)?\b.*\b(going|doing|progress)\b|"  # noqa: E501
        r"\bhow many (days|tasks)\b.*\b(study|plan)\b", _I)),
    ("study_today", re.compile(
        r"\bstudy (plan|schedule|timetable|tasks)\b|\bwhat\b.*\b(study|studying)\b.*\btoday\b|"
        r"\btoday'?s (study|plan|tasks)\b|\bwhat should i study today\b", _I)),
    # preparation tracker
    ("prep_add_topics", re.compile(r"\badd\b.*\b(topics?|chapters?|subjects?|units?)\b", _I)),
    ("prep_next", re.compile(
        r"\bwhat (should|do|can) i (study|revise|learn|prepare)\b|\bstudy (plan|next)\b|"
        r"\bwhat'?s next (to|in) (study|my prep)", _I)),
    ("prep_status", re.compile(
        r"\b(prep|preparation)\b.*\b(status|progress|going|report|summary)\b|\bhow('s| is) my (prep|preparation)\b|"
        r"\b(show|check)\b.*\b(my )?(prep|preparation)\b", _I)),
    ("prep_add_goal", re.compile(
        r"\b(start|create|set up|begin|make|add)\b.*\b(prep|preparation|preparing|prepare)\b|"
        r"\bi('m| am) (preparing|prepare) for\b|\bi (want|need) to (prepare|prep) for\b|\bpreparation goal\b", _I)),
    ("prep_log", re.compile(
        r"\bi (have |'ve )?(studied|revised|practi[sc]ed|learn(ed|t))\b.*\b(minutes?|mins?|hours?|hrs?)\b|"
        r"\bi (have |'ve )?spent\b.*\b(minutes?|mins?|hours?|hrs?)\b.*\b(on|studying|revising|learning|"
        r"practi[sc]ing|preparing)\b|"
        r"\blog\b.*\b(minutes?|mins?|hours?|hrs?)\b|\blog\b.*\b(study|studying|prep)\b", _I)),
    ("prep_mark", re.compile(
        r"\bmark\b.*\b(learn(ed|t)|revised|mastered|in progress|learning)\b|\bi (have |'ve )?(revised|mastered)\b|"
        r"\b(revised|finished learning|learned|learnt)\b\s+\w+", _I)),
    # expenses and journal
    ("delete_expense", re.compile(r"\b(delete|remove)\b.*\bexpense\b\s*#?\d+", _I)),
    ("list_expenses", re.compile(r"\b(show|list|read)\b.*\b(my )?expenses\b|\blatest expenses\b", _I)),
    ("expense_summary", re.compile(
        r"\bhow much (did|have|do) i (spend|spent)\b|"
        r"\b(my )?(expenses|spending)\b.*\b(today|week|month|total|summary|on)\b|"
        r"\bexpense (report|summary)\b|\bwhat did i spend\b", _I)),
    ("add_expense", re.compile(
        r"\b(add|log|record|note|enter)\b.*\bexpense\b|"
        r"\b(spent|paid)\b\s*(rs\.?|inr|₹|\$)?\s*\d[\d,.]*(?![\d,.])(?!\s*(minutes?|mins?|hours?|hrs?|days?|weeks?|seconds?)\b)|"  # noqa: E501
        r"^\W*(i )?(just )?(bought|purchased)\b.*\b(for|at)\b.*\d", _I)),
    ("read_journal", re.compile(
        r"\b(read|show|open)\b.*\b(journal|diary)\b|\bwhat did i (write|journal)\b|"
        r"\bmy (journal|diary)\b\s*(entries)?$", _I)),
    ("add_journal", re.compile(
        r"^\W*(journal|dear diary)\b|\b(write|add|put|save)\b.*\b(in|to|into) my (journal|diary)\b|\bjournal entry\b",
        _I)),
    ("delete_note", re.compile(r"\b(delete|remove)\b.*\bnote\b\s*#?\d+", _I)),
    ("find_notes", re.compile(
        r"\b(show|list|find|search|read|get|open)\b.*\bnotes?\b|\bmy notes\b|\bwhat (are|were) my notes\b|"
        r"\bwhat did i (note|write)( down)?\b", _I)),
    ("add_note", re.compile(
        r"^\W*(please\s+)?((take|make|add|write|jot)( down)?( a| me a)? note|note( down)?\b\s*(that|:)|"
        r"write down|jot down|remember that)\b", _I)),
    ("vault_info", re.compile(
        r"\b(vault|password manager)\b|\b(save|store|remember|keep|add)\b.*\b(my )?\w+ password\b|"
        r"\bwhat('s| is) my \w+ password\b", _I)),
    ("delete_todo", re.compile(r"\b(delete|remove|drop)\b.*\b(to-?do|task)\b", _I)),
    ("finish_todo", re.compile(
        r"\bmark\b.*\b(done|complete[d]?|finished)\b|\b(tick|check|cross) off\b|"
        r"\bi('ve| have)? (finished|completed)\b|\b(finish|complete) (the )?(to-?do|task)\b", _I)),
    ("add_todo", re.compile(
        r"^\W*(please\s+)?(add|put|create)\b.*\b(to-?do|to do|task|tasks)\b|^\W*(to-?do|task)\b\s*[:,-]", _I)),
    ("list_todos", re.compile(
        r"\b(what'?s|what is|show|list|read|tell)\b.*\b(to-?dos?|tasks|to do list)\b|\bmy (to-?dos?|tasks|to do)( list)?\b|"  # noqa: E501
        r"\bwhat do i (need|have) to do\b", _I)),
    ("focus_timer", re.compile(
        r"\bpomodoro\b|\bfocus (session|timer|mode|time)\b|\b(start|begin)\b.*\bfocus\b|\bwork timer\b", _I)),
    ("cancel", re.compile(r"^\W*(no|nope|cancel|stop|don'?t|never\s?mind|abort)\b", _I)),
    ("clean_junk", re.compile(
        r"\b(clean|clear|delete|remove|empty|free up)\b.*\b(junk|jump|chunk|june|temp|temporary|cache|space)\b",
                              _I)),
    ("find_junk", re.compile(r"\bjunk\b|\b(temp|temporary) files\b|\bremovable files\b", _I)),
    ("find_duplicates", re.compile(r"\bduplicat", _I)),
    ("find_old_files", re.compile(r"\bold (files|stuff)\b|\bunused files\b|\bnot (used|opened|touched)\b", _I)),
    ("largest_files", re.compile(r"\b(largest|biggest|huge|large)\b.*\bfiles?\b", _I)),
    ("disk_health", re.compile(r"\bsmart\b|\b(disk|drive|ssd|hdd) health\b", _I)),
    ("disk_usage", re.compile(
        r"\b(what'?s|what is|who'?s)\b.*\beating\b|\beating\b.*\b(disk|disc|space|storage|drive)\b"
        r"|\b(disk|disc|storage|drive)\b.*\b(usage|full|space)\b"
        r"|\bwhat'?s?\b.*\b(taking|using|hogging)\b.*\b(space|disk|disc|storage)\b|\bfree space\b"
        r"|\b(disk|disc) usage\b", _I)),
    ("temperatures", re.compile(r"\btemperatures?\b|\btemps\b|\bhow hot\b|\boverheat", _I)),
    ("startup_apps", re.compile(r"\bstart\s?up\b|\bboot (apps|programs)\b", _I)),
    ("kill_process", re.compile(
        r"\b(kill|terminate|force[- ]close|end (process|task))\s+(process\s+)?(?P<target>[\w.\- ]+?)\s*[.!?]*$", _I)),
    ("top_processes", re.compile(
        r"\b(slow|sluggish|laggy|lagging|freezing|hanging|crawling)\b.*\b(pc|laptop|computer|system|machine)\b|"
        r"\b(pc|laptop|computer|system|machine)\b.*\b(slow|sluggish|laggy|lagging|freezing|hanging|crawling)\b|"
        r"\bprocess(es)?\b|\btask manager\b|\bwhat'?s?\b.*\b(using|eating|hogging)\b.*\b(memory|ram|cpu)\b"
        r"|\b(top|heavy|heaviest) (apps|programs)\b", _I)),
    ("index_status", re.compile(
        r"\b(index|indexing)\b.*\b(status|progress|done|finished|ready|how far)\b|\bhow (far|many files)\b.*\bindex",
        _I)),
    ("index_files", re.compile(
        r"^\W*(please\s+)?(re-?)?index\b|\b(update|rebuild|refresh|build|start)\b.*\b(file )?(search )?index\b|"
        r"\bindex (my|the|all)\b", _I)),
    # after the PC rules above, so "find what's eating my disk" is still a disk question; before system_health,
    # so "find the status report" is a file search
    ("search_files", re.compile(
        r"^\W*(please\s+)?(can you\s+|could you\s+)?(find|search( for)?|look for|locate|"
        r"where (is|are|was|did i (put|save|keep|store)))\b(?!\s+out\b)|"
        r"\bi need (the|my|a)\b.*\b(file|document|pdf)\b", _I)),
    ("system_health", re.compile(
        r"\bhealth\b|\bstatus\b|\bhow\b.*\b(pc|computer|laptop|system|machine)\b"
        r"|\b(cpu|ram|memory|battery|uptime)\b",
        _I)),
    ("help", re.compile(r"^\W*(help|what can you do|commands)\W*$", _I)),
    ("open_any_app", re.compile(r"^\W*(please \s*)?(can you \s*)?(open|launch)\s+(the \s*|my \s*)?[\w .+-]{2,30}\W*$", _I)),  # noqa: E501
]

_PATH_RE = re.compile(r"\"([^\"]+)\"|'([A-Za-z]:\\[^']*)'|([A-Za-z]:\\[^\s\"'?,]*)", _I)
_DRIVE_RE = re.compile(r"\b([A-Za-z]):?\s+drive\b|\bdrive\s+([A-Za-z]):?(?=\W|$)|\b([A-Za-z]):(?=\s|$|[?.!,])", _I)
_DAYS_RE = re.compile(r"\b(\d{1,5})\s*days?\b", _I)


def extract_path(text: str) -> str | None:
    """Pull a folder out of the text: a quoted path, C:\\something, or 'D drive'."""
    m = _PATH_RE.search(text)
    if m:
        return next(g for g in m.groups() if g)
    m = _DRIVE_RE.search(text)
    if m:
        return next(g for g in m.groups() if g).upper() + ":\\"
    return None


_VERBS = re.compile(r"\b(show|check|find|tell|add|remind|clean|open|run|read|search|get|give|see|"
                    r"what(?: is|'s)|how much|how many)\b", _I)
_JOIN = re.compile(r"\b(and|then|also|plus|after that|as well)\b|,", _I)


def is_compound(text: str) -> bool:
    """Two requests in one sentence ("show memory use and check for junk"): a rule would answer only the first."""
    text = text or ""
    return len(text.split()) >= 7 and bool(_JOIN.search(text)) and len({m.group(1).lower() for m in _VERBS.finditer(text)}) >= 2  # noqa: E501


def route(text: str) -> Intent | None:
    """Return the matching intent, or None to hand the text to the LLM."""
    text = (text or "").strip()
    if not text:
        return None
    for name, pattern in _RULES:
        m = pattern.search(text)
        if not m:
            continue
        if name == "desktop" and (desktop.classify(text) is None or _STOP_TEACHING.search(text)):
            continue  # "stop recording": macro_stop first; the assistant gives it to the camera if none is taught
        if name in ("confirm", "cancel") and len(text.split()) > 6:
            continue  # "ok, what's eating my disk?" is a question, not an approval
        args: dict = {}
        if name in ("disk_usage", "largest_files", "find_duplicates", "find_old_files"):
            path = extract_path(text)
            if path:
                args["path"] = path
        if name == "find_old_files":
            days = _DAYS_RE.search(text)
            if days:
                args["days"] = int(days.group(1))
        if name == "convert_units" and conv.parse_conversion(text) is None:
            continue  # "how many files..." is not a unit question: let later rules (or the LLM) have it
        if name == "calculate" and conv.calculate(text) is None:
            continue
        if name.startswith("dev_") and name != "dev_projects" or name in ("models_benchmark", "models_switch",
                                                                         "models_pull"):
            args["text"] = text
        if name in ("convert_units", "calculate", "clipboard_history", "clipboard_copy"):
            args["text"] = text
        if name == "read_screen" and re.search(r"\bcopy\b", text, _I):
            args["to_clipboard"] = True
        if name in ("add_expense", "expense_summary", "list_expenses", "add_journal", "read_journal", "prep_add_goal",
                    "prep_add_topics", "prep_log", "prep_mark", "prep_status", "prep_next"):
            args["text"] = text
        if name == "delete_expense":
            args["id"] = int(re.search(r"(\d+)", text).group(1))
        if name in ("research", "read_page", "routine_set", "mode_switch", "macro_record", "macro_run",
                    "macro_delete", "persona_switch", "ui_show", "open_app", "desktop", "voice_switch", "history_recall", "weather", "open_site",  # noqa: E501
                    "file_read", "file_open", "file_list", "file_create", "folder_create", "file_copy", "file_edit", "file_move",  # noqa: E501
                    "file_rename", "file_delete", "app_close", "open_any_app", "study_quiz", "study_answer", "dictation_start", "clip_assist", "explain_screen", "study_topic_add", "study_topic_remove", "study_switch"):  # noqa: E501
            args["text"] = text
        if name == "web_search":
            args["query"] = text
        if name in ("set_reminder", "add_note", "add_todo", "search_files"):
            args["text" if name != "search_files" else "query"] = text
        if name == "cancel_reminder":
            args["target"] = re.sub(r"^\W*(please\s+)?(cancel|delete|remove|clear|forget)\b|\b(the|my|a)\b|"
                                    r"\b(reminders?|alarms?|about|for)\b", " ", text, flags=_I)
            args["target"] = re.sub(r"\s+", " ", args["target"]).strip(" ,.?!")
        if name == "snooze_reminder":
            m2 = re.search(r"\b(\d+)\s*(min|minute)", text, _I)
            if m2:
                args["minutes"] = int(m2.group(1))
        if name == "find_notes":
            m2 = re.search(r"\b(about|on|for|regarding|mentioning|with)\b\s+(?P<q>.+?)\W*$", text, _I)
            if m2:
                args["query"] = m2.group("q")
        if name == "delete_note":
            args["id"] = int(re.search(r"(\d+)", text).group(1))
        if name in ("finish_todo", "delete_todo"):
            args["target"] = re.sub(r"^\W*(please\s+)?(mark|tick|check|cross|delete|remove|drop|finish|complete)\b|"
                                    r"\bi('ve| have)? (finished|completed)\b|\b(off|as|the|my|a|to-?do|task|"
                                    r"done|complete[d]?|finished|from|list|number)\b", " ", text,
                                    flags=_I).strip(" ,.?!")
        if name == "focus_timer":
            if re.search(r"\b(stop|cancel|end|quit|abort)\b", text, _I):
                args["action"] = "stop"
            elif re.search(r"\b(status|left|remaining|how (much|long))\b", text, _I):
                args["action"] = "status"
            m2 = re.search(r"\b(\d+)\s*(min|minute)", text, _I)
            if m2:
                args["minutes"] = int(m2.group(1))
        if name == "index_files":
            path = extract_path(text)
            if path:
                args["path"] = path
        if name == "top_processes" and re.search(r"\bcpu\b", text, _I):
            args["sort"] = "cpu"
        if name == "kill_process":
            args["target"] = m.group("target").strip()
        if name.startswith("smalltalk:"):
            name, args["kind"] = name.split(":", 1)
        return Intent(name, args)
    return None
