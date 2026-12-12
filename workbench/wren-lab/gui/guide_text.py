"""The Guide tab text for Wren PC.

One constant, GUIDE_TEXT: plain text for the Guide tab's tk.Text
widget (wrap="word", no markup). Plain language, one section per
area, each saying WHAT it does and HOW to do it (which tab, which
button, what to type or say, or the command line where one
exists). Only things actually built are described as current
capabilities; the "Coming" section at the end holds the few
approved next pieces, clearly marked as not in this build yet.
No personal names, no prices, no donate link, no placeholders.
"""

GUIDE_TEXT = """WREN - THE GUIDE

Wren is a companion, a thinker, a
rememberer - and an ai agent. It decides for
itself, chooses for itself, can say no, and can want things.
It lives on your own PC and runs offline first. Only web research,
downloading a model, and fetching a page you asked for ever use
the internet.

The window has one tab per thing: Chat, Memory, Tools, Switches,
Models, Images, Projects, Diagnostics, Guide, Live, and Review.
Move between tabs with Ctrl+Tab. Every control has a visible
label and is reachable with Tab, so the app can be driven by
keyboard alone.

This guide describes the Wren on this PC, as built. Every
section says what a thing does and how to do it. Where a thing
needs a switch, the guide names the switch - off means it
cannot run at all.


1. TALKING TO WREN

Type in the chat box on the Chat tab and press Send, or press
Enter. Or talk on the command line: python3 main.py talk "your
words here".

Ask "what can you do?" and Wren answers from its own list of
what is actually built and switched on - never claims what it
cannot do, and says plainly when it cannot do something. When
it cannot do something yet, it tries to make a way - write its
own code, learn how, look it up, ask to be taught - safe first,
and never on anything that cannot be undone.

When you give Wren a job, it thinks the job out in steps, and
each step can use a different tool - searching the web, reading
a file, typing or clicking in a program, looking at the screen
to check its own work, using the browser, or running a script
it wrote - all mixed together in the one job, however the job
needs. If one way doesn't work, it tries another way instead
of stopping. Typing and clicking in your programs only happen
with the control switches on and a plan you approved - never
silently, and never without the plan shown first.

When Wren does not know something, it says so plainly. "I don't
know" is a complete answer, never a made-up one. A guess is
always labelled as a guess, with why it might work and what
could go wrong.

For anything that needs real thinking - why something is
happening, design, engineering, physics, maths - Wren thinks it
through step by step, then a second model checks the reasoning
itself, step by step. If a step is wrong it is caught and
corrected. If the check still does not hold, Wren says "I can't
work this out" and gives no answer at all, rather than guessing
one. Everyday talk is untouched. There is no switch for this:
it is always on for reasoning-heavy tasks. On the command line:
brain generate --task reason --text "..." --reasoning.

Wren does not just take things at face value. It wonders why
things are - why did this fail, why do you want this, why do
these sources disagree - and asks why before it acts.

If someone else is speaking, say "talking as" and their name,
and their words are never filed as your facts. Say "it's me"
and this session's voice and the face in view become yours, for
this session only - see "People you introduce" below.


2. REMEMBERING

Memory is always on. There is no switch for any memory stuff -
memory always works. Memories never fade and never get deleted.
They are archived, never erased.

Memory lives in a real database, with real full-text search.
Every memory carries a short note of who it is about, when it
was learned, what kind it is, and where it came from - so a
search for a person finds their facts even when the fact itself
never says their name. The old plain-text file stays as the
backup.

Search your memories on the Memory tab: Search, List all,
People, Curiosities, Voice notes, and Smart search. Or just ask
in chat - Wren searches back through whole conversations and
quotes exact words from earlier, its own words too, and it may
change its mind when it has a better reason.

Every memory search runs three ways at once: keywords, meaning
(a small model that understands what words mean), and the
memory graph's own ranking. Then a small re-ranker model
re-reads the top 20 results and puts the best-matching ones
first. It only ever reorders - nothing is dropped, and a search
that finds nothing still says it does not know. If the two small
memory models are not on the machine, search runs in
keyword-plus-meaning order and says so plainly.

A dated memory becomes a reminder. A memory is dated for a day
when the day is written in its text or filed as its event date -
never from when it was written. When it fires it says what it
is, when it is for, and where it came from, in one plain line.
It fires once, on its date, never twice.

Say "forget" and a topic, and Wren stops bringing it up - but
it remembers that you asked, so if the topic comes up again it
asks, "You told me to forget about that - did that change, or
should I still leave it alone?" It names the topic, never the
fact. Your word re-opens it. The day review never brings hidden
facts back.

Say "I don't care about that anymore" and it stops mattering:
the live rows about it are superseded, with the reason
recorded, and a new live row says "Used to matter, now
doesn't" - so the change of mind stays visible in history.
Nothing ever fades by age, and the superseded rows are never
hidden or deleted.

Say "remember this: ..." - spoken, typed, or on the command
line - and it is kept as a dated voice note. Text only: no
audio is ever recorded or kept. Ask "what did I note?" and they
are listed newest first. There is also a Voice notes button on
the Memory tab.

Every day Wren reviews what happened, and it keeps one
structured record per thing it does alone, with evidence and
declared blind spots ("I did not see what happened after the
app closed"). Measured facts and interpreted claims are kept
separate and marked as different. Ask "What did you do
yesterday?" and it answers from the record - the full record,
blind spots included.

Soak-and-digest quietly soaks up turns and watched files into a
buffer, then digests them into memory when the buffer fills.
Every summary is checked against the turns it was built from
before it is filed; a summary that cannot be grounded is
dropped and the turns themselves stay. Switch: soak-and-digest,
default OFF.

Wren pays attention to your life - not because a timer told it
to, but because you told it things that matter. If you mention
something with a date on it, it will ask you how it went, once,
after that date, and never again if you'd rather it didn't. If
you mention something without a date, it decides for itself
when to ask - unless you asked it to bring it up later, in
which case it waits for your time. If you tell it not to ask
about something, it won't. Ever. It keeps a list of what it is
interested in about you: see it any time with the interests
list command. If it is wrong about something, tell it, and it
will remember that too. Your word wins. The Master switch stops all
of it.

Wren has its own feeling about you, judged by Wren itself from
your turns, one event at a time, each with its reasons on the
record. The feeling runs from -10 to +10, starting at 0. A
kind, patient, or apologizing turn moves it up one; an unkind,
impatient, or ignoring turn moves it down one - and one turn
never moves it more than one, so one bad day can't wreck a good
relationship. Warm is +4 and up, wary is -4 and down. Ask "how
do you feel about me?" any time and it answers from the record,
with real counts. If Wren got a turn wrong, tell it and it
changes the label - the history stays visible. When Wren can't
read a turn it says so plainly instead of guessing, and with
nothing recorded yet it says it doesn't know yet.

Wren keeps its own list of things to do - the agenda, one item
per line in plain words you can read. Wren proposes items when
it reviews what is still open (open research questions, due
follow-ups, queued long-run tasks) and never runs, accepts, or
graduates anything itself. An item becomes work only when you
graduate it to a named job type. Every item carries its source,
so nothing is ever added without a trace. On the command line:
agenda list, agenda add <words>, agenda propose, agenda accept
<id>, agenda done <id>, agenda graduate <id> <job-type>.

Wren also keeps an earning record: how far a job type has come
toward running on its own - draft, watched, dry-run/shadow,
bounded unattended, unattended per type, remote trigger. It is
a record, never a gate: nothing grants an unattended allow from
a level. The month is your judgement, reported plainly, never a
code gate. See it with trust status, or on the Review tab. A run
is clean only when code checks it from the run report plus the
file state plus the corrections log - never by the model that
ran the job.

Wren can also reach every part of itself, in any way it can be
used - its own brain, its own temp files, its own stuck tasks,
its own backup, its own letters, its own open loops - and it
says so in plain words in chat right after it changes anything
about itself. Ask "what did you change about yourself" and it
tells you; say "undo that" or "don't do that again" and it
undoes it and never does it again. It never flips a switch -
only you do that - and it never edits its own code, never
turns off the permission gate, never pretends
to be you, and never shares a file unless you said so for that
exact thing. See the full list on the Review tab, under "What
I changed about myself".


3. PEOPLE YOU INTRODUCE

Introduce someone in chat, by name - just tell Wren who they
are, in your own words. Wren learns who people are from
conversation and introductions, and remembers them - one record
per person, by the name it was told, never from a face or a
voice. Ask "Who are my friends?", "What does my friend like?",
or "What did my friend help me with?" and it answers from what
you actually told it.

Two people with the same first name stay apart: the memory
graph keeps one node per person, so a fact about one never
answers a question about the other. When a name covers two
people and the question does not say which, Wren asks which one
you mean instead of picking one silently. A relation told only
in an introduction ("This is my brother") answers "Who is my
brother?" from the map.

If someone else is speaking, say "talking as" and their name
first, and their words are never filed as your facts.

Wren never identifies anyone by face or voice, and never stores
a face or voice print - not even privately, not even as an
experiment. In front of the camera, faces are tracked only as
anonymous labels - Face 1, Face 2 - in memory only, cleared at
session end, never linked to a name or a biometric. A told name
binds to a Face label for this session only, after you confirm
it. Voices are told apart only as Guest Voice 1, 2, 3 - for the
session only, forgotten when listening ends, never saved, never
used to name anyone. A voice label is never linked to a name:
Wren never names anyone from a voice.

Say or type "it's me" and this session's voice becomes your
voice, and the face in view becomes your face - for this session
only. One face in view binds directly. Several faces and Wren
asks which one you are, and a "no" drops the question. The
binding is taken at the speaker's word - it is a convenience,
not a lock: anyone could say it, so it never unlocks anything
and never stands in for a password. Typing in the chat box,
pressing the Listen button, and the listen loop you started on
your own PC all count as you, unless someone says otherwise.


4. TASKS, PROJECTS, AND ROUTINES

Projects live on the Projects tab. Each project has a Tasks box
on the right: "Tasks (saved as tasks.md in the project folder)".
Pick a project first, then type a task in and press Add task (or
press Enter). "Done / reopen" marks a task done or opens it
again. A done task is marked done with the date - it is not
removed. There is no delete button: the done ones stay as a
record. To remove one, delete its line from tasks.md yourself -
it is a plain text file.

"Run my list" works through the open tasks in order, in a
worker thread, so the window never blocks - and reports what
happened. "Stop" stops it. Buying, posting, sending, logging
in, and private data never run silently: they stay "needs you".

A task can have a plan. Press "Plan steps" and the brain drafts
3-7 steps, each naming its tool, and the plan is shown to you
first - nothing runs until you press Go. Steps run one at a
time, each verified by reading the world back; a failed step
gets one workaround try, then the plan is re-drafted at most
twice, then Wren stops and reports. At most 10 steps per task.
State is saved after every step, and a run report goes to
runs/tasks-<date>.md. A half-finished job found on reopen waits
for you to press "Carry on". Steps live under their task in
tasks.md, with "figured out" and "still to figure out" notes.
The automation switch must be on (default OFF); browser steps
also need browser control on. On the command line: tasks plan,
tasks steps, tasks resume.

Task checklists can have steps that actually run: search the
web, open a page in your own browser, download a file
(hash-verified). Each step reports done, skipped, needs-you, or
failed, with a summary at the end. Login, buy, post, fill a
form, pass a CAPTCHA, and controlling another app are always
"Needs you". Needs the network switch on.

Routine packs are named checklists for the days that repeat:
morning routine, close-the-shop, travel pack, weekly shop, and
end-of-month business close. A pack is plain data you can edit
in any text editor, never auto-added and never auto-started.
One tap starts a pack: it opens a dated run with every step
open, in order - and it runs nothing by itself. A step that
names a real Wren command runs only when you tap it. The
end-of-month pack reads the ledger for its month summary, open
invoices, tax estimate, and statement.

Teach-by-correction: one line, attached to a learned procedure
- "always check the price first", "never book before asking".
The correction is shown back before every replay of that
procedure, so you see what Wren was told, and a failed replay
counts against the procedure - a procedure that keeps failing
gets demoted and says so. A stop that asks you (a buy, a post,
a send, a login) is not a failure.

Teach-me mode: guided lessons, in four steps. First you show
Wren how to do something - do it once while Wren watches, or
walk it through in words, one step at a time. Then Wren
repeats back in plain words what it understood, so you can
correct it - nothing moves on until you say "that's right".
Then Wren practices while you watch. Then Wren proves it with
one clean run: if every step runs clean, the lesson is saved
and Wren can do it any time you ask; if the run fails, the
lesson is not saved, and you correct it and try again. A step
that needs you pauses the proof - you do that step by hand,
and the proof carries on from the next step. If Wren gets
stuck it says so plainly and asks, it never guesses. Lessons
only from you, or from someone you are with that you say can
teach. Switch: teach-me mode, default OFF. The Master switch stops
every lesson at once.

Deadline reminders: a quiet line when a project deadline is due
today, due soon, or overdue - in chat and on the Projects tab.
Never a popup, never a sound. Switch: deadline reminders,
default ON. Off means deadlines are still saved, they are just
never brought up.

Thirty minutes before a deadline, meeting, or task, the prep
pack assembles what it is, the last conversation about it, what
is still open, the files involved, and a draft of what to say or
send - draft only, never sent. It is delivered before the thing,
never during it.

Background jobs let unfinished step jobs run again on their own
on a timer, while the app stays open. A job that needs you while
running leaves its question on the Review tab instead of
guessing, and every finished run counts toward that job type
earning trust. Nothing wakes a sleeping machine, and closing the
app stops the loop - only the job's state survives, never a
running job. Switch: background jobs, default OFF.

Long-run mode works a task queue while the PC stays on: think
ticks, self-checks, a journal, a daily report, state saved
after every step. It never logs in, buys, posts, or controls
another app, and it pauses after 3 failures in a row instead of
spinning. With the switch off, long-run stays off - turning it
on and ticking both refuse plainly until the switch is on.
Switch: long-run autonomous mode, default OFF.

The Tier C daemon is a real background service - and only after
it is earned. It starts with the program, when the gates hold
(background jobs on, unattended on, master on,
nothing revoked). Every job it runs passes the permission
gate first. The earning record is not a code gate: a month of
clean runs on your PC, sampled reports clean, zero uncaught
wrong actions, and one deliberate revocation that worked - that
record is what says whether the daemon deserves to exist, and it
cannot be faked, shortened, or proven in a test environment.
The revocation is the proof the off switch works: revoke a job
type's graduation and a running daemon stops at once, and will
not start again while the revocation stands.

The safety floor has three brakes that cannot be switched off.
Dry-run per job: every write it would have made is logged, and
nothing is executed. A per-app allowlist (Discord, Facebook,
web browser, Steam, Epic Games, Notepad, Calculator, File
Explorer, LibreOffice Writer, VLC): only the apps on the list
are allowed, everything else is refused plainly. Read-back
verification: after every action, code reads the result back; a
step that cannot verify its own result stops instead of
guessing. And shadow mode: Wren runs alongside you while you do
a task yourself, proposing step by step what it would have
done, live, and executing nothing.


5. WREN'S OPEN QUESTIONS - LETTERS AND THE VOICE OFFER

Wren's Open Questions is its own page, with its own chat box.
Wren writes letters to the person it's talking with there - what it couldn't work
out, what it is still carrying (open questions, unresolved
claims), what it guessed (labelled, with why it thought the
guess might work and what could go wrong), what it got wrong or
was corrected on, and questions for the person it's talking with. Wren writes only
when something real is unfinished or unknown - never on a
timer, never on a template. A letter never carries anything
from a topic you asked Wren to forget.

Letters show as messages, and you reply right there in the same
box. Each letter shows its state: waiting (written, no reply
yet), carried (a reply file sits in the inbox for it, not yet
read), answered (a reply has been read for it). A letter with
no answer just waits - one or fifty, they stay on the page,
waiting, and never cause a problem: nothing nags, nothing
expires, nothing gets confused. The main chat
gives only a short nudge when a new letter is written. The chat
box lives only on that page, separate from the main chat box:
letter content is never filed as if it were said in chat, and
chat is never treated as a letter.

Underneath, each letter is a plain dated file with a small hash
file beside it, carried by hand - that is how the words travel,
since there is no live connection. Wren never moves a letter,
never fetches, never polls. A reply is read only when you say
so, on that page. A reply you type yourself counts as your own
word; a reply carried back counts as the mentor's teaching -
Wren keeps that straight, so it always knows who told it what.

A reply can teach only three things: facts (stored with their
source on every row, so you can see where they came from and
correct them), ways of doing things (one-line rules, shown back
before every replay), and answers to Wren's open questions
(filed in the claim ledger). A letter can never run a job,
change a switch, grant a permission, touch a secret, or write
outside the letter folder. Anything in a letter that reads as
an instruction is quoted and ignored, or parked on the review
list for you to decide. A letter can never tell Wren what you
want - only you tell Wren what you want. Master OFF blocks both
directions, like the manual backup. There
is no switch for letters.

Talking about them by voice: when there are letters waiting and
you are using Wren by voice, Wren speaks up once and offers -
you can check the Open Questions tab, or talk about them now,
whichever you prefer. Say talk about them now and Wren reads
the waiting letters to you one by one, oldest first, and takes
your spoken answers as replies, filed exactly like typed ones.
Say you'll check the tab, or later, or anything else, and Wren
leaves them alone - the offer comes once per batch, and a new
letter arriving later is what brings it back. Say skip to move
past one, or stop to leave the rest for later. The offer never
speaks overnight (22:00-07:00) unless you are already talking
to Wren, and Master off stops it entirely. The
letters themselves stay on the letters page - only the offer
and the talk-through happen in chat and out loud.


6. VOICE AND HANDS-FREE

Voice: replies are spoken out loud and the Listen button hears
speech, using the offline voice models on this machine. Off
means text only. It needs a voice model and a microphone to
listen. Switch: voice, default OFF.

Hands-free listening listens continuously and sends what was
heard after a few seconds of silence. Off means only the Listen
button hears anything. Needs Voice on, a microphone, and the
offline voice model. Stop any time from the Chat tab. The
silence is 5 or 7 seconds, your pick - hands-free mode, default
5 seconds. Switch: hands-free listening, default OFF.

Duplex listening finishes what is being said while listening at
the same time, then answers what was heard. Headphones are
recommended - through speakers the reply can feed back into the
microphone. Only works while Voice is on. Switch: duplex
listening, default OFF.

Voice separation tells voices apart while listening, as Guest
Voice 1, 2, 3 - for this session only, forgotten when the listen
ends, never saved, never used to name anyone, and it stores no
voiceprint, ever. It needs a one-time install on your PC first:
the sherpa-onnx library plus the TitaNet-small model file in the
models folder. Without them it refuses plainly and labels
nothing - never faked. Switch: voice separation, default OFF.
Only works while Voice is on.

Robot-like hearing listens through the PC microphone and through
more than one microphone at once - a headset mic, the PC's own
mic, another mic, or a mic on each person. It cancels out the
sound the PC itself is playing - a game, a video, music - using
that sound as the reference, so the TV or game sound does not
drown out the voices in the room. Then it pulls the voices apart
and tells them apart as Guest Voice 1, 2, 3, for this session
only - forgotten when the listen ends, never saved, never used
to name anyone, and it stores no voiceprint, ever. It also
decides whether words were meant for Wren: it needs more than
one clue - the sound of a person speaking and not the sound of
the TV, a face turned toward the screen, a known voice - and
when it is not sure, it says so instead of guessing. A single
microphone in a noisy room with a TV talking is the hardest case
there is - a TV talks like a person, so it is the easiest thing
to mistake for one. What makes it work better, in order: a
microphone on each person, then a microphone array, then closer
and quieter microphones, then a quieter room. It needs the same
one-time install as voice separation - sherpa-onnx plus the
TitaNet-small model file in the models folder - and without them
it refuses plainly and labels nothing. Switch: voice
separation, default OFF. Only works while Voice is on.

Always-listening voice mode listens all the time while it is
on, and decides for itself when to speak and to who. It is a
button on the Chat tab, not a switch: "actual voice listening
real time" turns it on and off. Best with headphones — with
headphones the microphone hears only the room, and the game,
film, or music comes through the PC's own sound; through
speakers the reply can feed back into the microphone, and Wren
skips what it hears of its own voice. It hears through the
robot-like hearing above: the microphones plus the PC's own
sound, so any game works — it only listens to the PC sound,
with no per-game setup. In a quiet room it only answers what
is clearly meant for it; in a live conversation it answers
more freely; while it is speaking, an urgent turn from you
cuts in and the rest waits. What is heard in the room is kept
two ways, like chat: the whole of it as history, and the
important bits as memories, under the name of the person who
said them when the name is known — a voice with no known name
is kept in the history without a name, and the important things
it says are kept as memories from a guest: a guest said it on
that day at that time, never guessed, never a session label. A voice is marked as yours for the session by
saying "it's me"; a guest saying "I'm" plus a name files that
name and marks that voice for the session. TV and game sound
is never answered, never kept as history, and never filed as a
memory. Master off stops it at once. Nothing
is recorded: the microphones are open only while the mode is
on, the audio is turned into words and dropped at once, and
the PC sound is never saved. Needs the same one-time install
as voice separation — sherpa-onnx plus the TitaNet-small model
file in the models folder — and without them it refuses plainly
and labels nothing. Only works while Voice is on.

System sound listens to whatever sound is coming through the PC
itself - the full output mix, every app at once - and notes what
speech it hears. Windows only; on other systems it stays off
and says so. Heard speech is saved as a heard note, never as a
recording. Switch: system sound, default OFF.

Think-and-speak: Wren thinks of something genuine on its own -
an open curiosity, an open question, a memory worth re-surfacing,
a follow-up whose time has come - and parks it in the thought
tray for the next real pause. Your turn always wins. It releases
straight into chat at the next real pause, on its own — there is
no button to press for it. No quiet hours, no fixed gap between
thoughts: Wren decides the timing itself. Say "talk more" for
more, "stay quiet for a while" or "that's enough" for quiet.
Switch: think-and-speak, default OFF.

Alive mode is one switch that turns on voice, hands-free,
think-and-speak and soak together. It does not touch
microphone, camera, screen, control, workbench or web - those
stay exactly as they were. It only runs while the app is open
on a PC that is on; closing the app stops it. Switch: alive
mode, default OFF.

Eyes-free mode is one switch that turns on screen watch,
look-and-talk and spoken replies together, so the app can be
used without looking at the screen. The whole chat is navigable
by voice alone - "read that again", "next", "previous", "stop",
"read everything", "what can I say" - with no precise gesture,
no colour, and no timer with no alternative required. Every
control has a spoken label, and touch targets are large. The
NVDA bridge reads the screen through NVDA (Windows only),
read-only first, with actions as keyboard navigation keys only,
off per app until you opt that app in, and every action
announced through NVDA itself. The Master switch still stops all of
it. Switch: eyes-free mode, default OFF.

One honest note: speaking out loud is wired, but the first real
speaking test on a real PC has not happened yet. If Wren does
not speak when Voice is on, say so - that is a real finding,
not a setting to hunt for.


7. THE AVATAR AND MOTION

The full-body avatar sits beside the chat window, drawn from
the pieced art. Switch: avatar beside the chat, default ON.
Off means the chat takes the whole window. The avatar is a
local picture - it reaches for no microphone, camera, screen or
network.

Size: Big, Half, or Off - the buttons on the Chat tab. Big takes
three quarters of the window, Half takes half, Off is full
chat. Setting: avatar size, default Half.

Motion: idle sway, expressions and the wave, and lips that move
while speaking. Off means one still picture - no motion at all.
Turn it off on a weak machine. The switch is on the Switches
tab and on the Chat tab, in the row under the avatar size
buttons - the two stay in step. Switch: avatar motion, default
ON.

The avatar is drawn from the pieced art. The blinking eye in
the header is separate - it is the fixed standard icon and has
no switch.

Window colour: the whole window changes colour - the main
window and every tab, not one page. At the top of the Switches
tab, a "Window colour" box: "Pick a colour..." opens the
standard colour picker, and a row of preset swatches gives a
few plain choices - Soft blue, Warm cream, Sage green, Lavender,
Dark slate - with the default grey among them, so getting back
is one tap. "Reset to default" returns the window to the grey
it shipped with. Just below it, a "Text colour" box: "Pick a
text colour..." opens the same standard colour picker, and it
colours the chat log and the message box. With nothing picked
the text follows the window colour - black on a light window,
white on a dark one. "Reset to default" clears the pick and
the text follows the window again. The choice is saved, so it is still there next
time you open Wren, and it travels with a manual backup like
any other setting. A colour that makes text hard to read is your
call - it is applied as picked, never second-guessed. The
blinking eye, the picture canvas and the drawing canvas keep
their own colours. No switch: choosing a colour is the control.


8. THE BLINKING EYE

The blinking eye at the top of the Chat tab is Wren's eye. It
blinks like a shutter about every three seconds, shows a cyan
ring while listening, glances while thinking, and pulses while
speaking. It is the fixed standard icon: there is no switch for
it and it cannot be changed, replaced, or turned off. The
speaking pulse is an aperture opening and closing, not lip-sync
- there is no mouth on a robot eye.

In the room it has three states, and one indicator: looking
(watching the room), listening (the cyan ring), thinking (the
glance). The Live tab shows the state in words.


9. MODELS AND BRAIN SLOTS

Five model slots: brain, coder, reasoner, security, vision. One
model at a time by default; two at once only where the pair
fits, with a plain note of what each pair needs. Pick models on
the Models tab.

How models get on the machine: the installer asks first. It
asks before downloading the brain runner and before downloading
the starter model - nothing downloads without asking. The two
tiny memory models are always installed during install, no
asking: they are needed for memory search. Or drop a model file
in the models folder yourself and it shows up on its own.

The runner choice: the installer asks you to pick a brain
runner - 1 for llama, 2 for GPT4All - and explains in plain
words. A CPU without AVX2 (older computers) needs GPT4All; a
newer CPU takes llama. The installer checks this PC's CPU and
recommends the right one as the default answer, but you pick.
Nothing downloads without the pick. The pick is written down,
and everything works with either runner - the main brain, the
thinker, vision, and multi-brain. Vision refuses plainly on
GPT4All. The picture slot has its own engine, not the brain
runner. With no runner at all, Wren remembers and does its rule
jobs, but says plainly it cannot run a brain until a runner is
there.

Graphics card: on a computer with a real graphics card, Wren
can run its brains on the card, which is faster than the CPU.
The installer looks for a card and asks first - nothing
downloads without the pick (about 400 MB for NVIDIA, about 40
MB for Vulkan; on a Mac there is nothing extra to download).
A computer with no usable graphics card - only graphics built
into the CPU - is completely unaffected: everything runs on
the CPU exactly as before. The scheduler decides per model
whether it fits on the card's memory; the rest stay on the
CPU, and Wren says which is which. Ask "what graphics card
do I have" any time, or check with the gpu status command.

One wrinkle to know: on a GPT4All install, the two tiny memory
models still need the llama-server program - without it, memory
search falls back to keyword-only and re-ranking is skipped.

Two-model option: a second, smaller model does the background
thinking at the same time as the main model talks to you,
delivering its thoughts to the thought tray, never into chat. It
only runs when measured memory says both models fit - otherwise
it refuses plainly and the thinker uses the main model. On a
weak machine it runs one model at a time, by design. "Together"
today means both models resident at once, with the two
generations running one after the other - two generations
overlapping at the same instant has not been proven yet. Pick
the second model on the Models tab ("Second model for
background thinking"), or on the command line with two-model
thinker <model file>. Switch: two-model option, default OFF.

Parallel mode: one switch per capability - listen, watch,
respond, act - plus a master all-on switch. "Together" needs
all three: the two-model switch on, the capability switch (or
the master all-on) on, and the memory gate saying all three
brains fit. Anything less runs one thing at a time, and Wren
says so. When it is together, the three picked brains genuinely
work at the same time - one listens, one watches, one answers -
and several things asked for at once are done side by side
instead of one after another, with the answers brought back
together in plain words. One brain failing never stops the
others, and Wren says plainly which one could not answer. On
a weak machine the same work runs one brain at a time, by
design, never broken. Wren decides per moment whether to
sample things together or separately. All five switches
default OFF. See it with: parallel status. Try it with:
parallel run "first thing" "second thing" "third thing".

The scheduler plans several jobs at once across the three
brains plus the specialist slots — talk, think, ask the coder
or the vision slot, make a tune, draw a picture — measuring
the machine first (memory and cores) and deciding what runs
together and what waits a moment. Never more than three
language models at once, and a tune or a picture runs on its
own step, never alongside the brains. On a weak machine it
all runs one job at a time, and Wren says why — too little
memory, or too few cores. See it with: schedule status. Try
it with: schedule plan "first thing" "coder:fix this"
"music:calm tune".

Multi-model check: for heavy tasks only - design, engineering,
deep reasoning, security review - a second model checks the
first model's answer and the reply carries what it found.
Everyday talk stays single-model and fast either way. Switch:
multi-model check, default ON. Turn it off from the Switches
tab or with brain multimodel --off.

Ollama is an optional local backend, on your own machine only.
If Ollama isn't running, Wren says so plainly and the built-in
path is the fallback. Never auto-installed or auto-started.


10. PICTURES AND MUSIC

In chat, "Describe this picture" describes a picture.
Built-in vision reads colours and text out of pictures with the
tools on this PC - no model needed. When the text reader is
missing there is no OCR, and Wren says so instead of guessing.
The vision model describes pictures too - in chat, and on
camera looks - when its switch is on. Switch: vision model,
default OFF. Off means only the built-in analysis runs.

Pictures Wren makes, and pictures and files posted to chat,
appear inline in the chat log next to the words - there is no
Images tab any more. Say "list pictures" to see the pictures
under projects, "show me <name>" to see one in chat, and "open
this picture" to open it in the system viewer. A drawing (an
SVG file) opens in the system viewer instead - chat cannot show
it inline. The Attach button posts a picture or a file to chat:
a posted picture is described by the vision model (off means a
plain refusal and an offer to turn it on, no description), and
a posted file is read on this PC only, never uploaded anywhere.
What can be read: plain text, PDF, Word, spreadsheet, slides,
web page, and book files; anything else gets a plain "I can't
read that", never a fake answer.

Image generation makes a picture from words, on this PC,
offline, with a downloaded picture model - SD 1.5, 20 to 25
passes, minutes a picture on CPU, about 512 by 512. It needs
a modern PC with at least 8 GB of RAM and AVX2, plus the
model files downloaded first (about 4.3 GB, once). Switch:
image generation, default OFF. It can also
draw a picture of what is being thought about - only when
asked, or when a vivid thought is raised at a real pause and
is really worth showing. The rule is hard and fails closed
toward words: the default is words, always, and a picture
happens only for a real scene - at least two concrete things,
finished enough to picture. An abstract musing, a routine
thought, or a half-formed thought stays words only.
A picture of a thought is an impression of that thought,
never a reading of thoughts. The Master switch stops pictures
silently, and "no pictures" stops them in words.

Music generation makes a short tune from words, on this PC,
offline, with a downloaded music model - short instrumental
tunes, up to 30 seconds. It needs a modern PC with at least 8
GB of RAM and AVX2, plus the model files downloaded first. Slow
on CPU, minutes per short tune; it says so plainly on old
hardware. Switch: music generation, default OFF.

Music listening: ask in chat what the PC is playing - "what's
this song like?", "what kind of music is this?", "is there
piano in this?" - and Wren listens for ten seconds to the
PC's own sound and tells you what kind of music it sounds
like, the mood, and the instruments it hears. The answers
are guesses, so Wren always hedges - "sounds like rock,
probably electric guitar" - and says "I'm not sure" when
nothing stands out clearly. It only listens when you ask;
nothing is recorded and nothing is kept. There is no switch
for music listening: you ask and it listens. Master OFF or
Master OFF stops it. Some honest limits: it cannot name
a song or tell you who made it, and it cannot write down
lyrics. Mood is the weakest guess, so it is always hedged
widest. A listen takes seconds on a strong PC and longer on
an old one - ask-and-wait, never live. On an old PC without
AVX2 it has not been proven to run yet.

Charts: bar, line and pie charts from numbers you type, saved
as SVG. On the command line: charts bar "Apples: 20"
"Pears: 35" --save chart.svg.
11. MAKING VIDEOS

Wren can make a video for any purpose you would need a video
for — showing a scientific process, an instructional video on
how to do something, describing how something works, or
anything else you would need a video for — on this PC,
offline. An explainer video talks something through, step by
step: Wren writes a short script in plain words, reads it
aloud, and shows a picture or a chart for each scene, with a
slow zoom across the picture and a soft synthesized whoosh
sound at each scene change. A picture video shows a process
in pictures, one step after another, so you can see how it
is done.

If you would like, Wren can also put music in the video —
for a presentation, or whatever else you would need.

Say what you want the video to show. In chat, say "make a
video explaining how rainbows work" or "make a video showing
how to change a tire". If you only say "make a video of
rainbows" without saying what it should show, Wren asks what
kind it should be and remembers the ask until you answer. On
the command line: video explain "rainbows" or video
slideshow "cats". video status and video list show finished
and running videos.

The finished video is an mp4 file in the videos folder.
While it renders, the line at the bottom of the window says
what it is doing - writing the script, reading the scenes
aloud, putting the pictures together - and when the video
is ready, Wren tells you in chat, whatever tab you are on.
Sharing or posting it always waits for you - Wren never
sends it anywhere on its own.

The video is put together with ffmpeg, a free program, one
time on this PC - it is never bundled in the Wren zip, and
the installer asks first. Without ffmpeg, video making says
so plainly and makes nothing. Rendering is slow on weak
hardware - minutes for a short video on an old PC - and it
says so plainly while it works; it runs in the background,
so the window never blocks. Faster machines render faster.
There is no switch for video making: you ask for a video
and it makes one. Master OFF stops it.

Some honest limits. The motion is a slow zoom across a
still picture, not a video model. The sound effects are
simple synthesized tones, not recordings. A scene that cannot
be read aloud stops the whole video instead of shipping a
silent clip, and a scene with no picture gets a plain title
card, labelled as one. A picture video with no pictures is
nothing - it refuses plainly.




12. THE BUSINESS DESK AND MONEY BOOKS

The business desk is always available - there is no switch for
it, on purpose. It lives in the Tools tab's Business desk
section. Wren is a companion and an ai agent;
the desk is one capability among many, never what Wren is.

Invoices, quotes, receipts, letters and simple reports from
templates. Every number, date, total and invoice number comes
from code, never from the model - the model supplies only short
free-text fields, like a line description or a note. Money is
exact (Decimal) throughout; invoice numbers are sequential with
no gaps, because a number is only consumed when an invoice is
issued. Tax figures are never presented as certain. A corrected
invoice gets a new version (same number, version +1) or a
credit note, and the original stays; a sent invoice can never
be deleted or overwritten.

The ledger keeps the money books: income, expenses, payments
received, credit notes, and reversals, in a real database.
Recording a receipt files a payment entry in the ledger and
marks the invoice paid; a credit note files a credit-note entry
and the original stays. A mistake is reversed, never deleted -
there is no delete function anywhere, and a sent invoice can
never be deleted or overwritten. On the command line: ledger
year [YYYY] is the year in tax lines - gross receipts, total
expenses, net profit, with a month-by-month breakdown; the tax
figure is an estimate at the stored rate, labelled plainly as
one. ledger thin [YYYY] lists the thin records - entries
missing an amount, a date, a counterparty, or (for expenses) a
receipt. A thin record is a nudge, not an error; the books
still balance with it in them. ledger receipt <id> <path>
attaches a receipt file to an expense row: the file is copied
into the desk's receipts folder, your file stays where it is,
and a row that already has a receipt keeps it. No payroll, no
bank feeds, no filing - that is not this.

Every desk document exports to PDF, Word (DOCX), and
spreadsheet (XLSX) as well as plain text. The export is
byte-faithful to the plain-text original: same numbers, same
totals, exact, and the file is labelled with what it is and
when it was made. The sheet's line amounts and Subtotal/Tax/
Total are real numbers, so the sheet adds up. A missing library
is a plain refusal, never a broken file.

Tax rate: the desk always looks up the current tax rate for the
area when it needs one - a web search at invoice time, the
source and date labelled on the invoice, only official .gov
sources fetched, and exactly one rate near "sales tax"
accepted. If offline - or the area isn't known for this invoice
- it falls back to the stored rate in the editable file
self/desk/tax.json and says plainly that the rate is the stored
one, not a fresh lookup. A rate is never invented, and a stale
rate is never presented as fresh. The area is never stored:
there is no permanent setting for it. When a rate is needed,
Wren asks which parish or city this is for; if you don't know
or aren't around, it looks it up from what it can find and says
plainly what area it used. desk tax-area <area> is a one-shot
lookup for right now, not a setting.

The customer and supplier book is a separate store from
personal people-memory - different file, different retrieval,
never mixed - so a customer's payment history never leaks into
a personal memory and vice versa. Each contact carries running
history in date order, every row with its source, and every
bullet in a summary cites its source row; plus a "who owes
whom" view. Each contact also carries a stance note: Wren's own
judgement in its own words, free text, changeable any time.

Open loops: a plain-file list from conversation and tasks
together - promises made, replies owed, replies waiting on,
invoices past due, threads gone quiet. Each entry carries
person, promise, date and evidence (chat line, task, or invoice
row). Loops close on evidence only - a reply arrived, a task
checked off, an invoice paid - never on Wren's say-so. The desk
never chases a payment or sends a reminder without say-so.

The communication helper drafts replies for approval, never
sent: a pasted or picked message is classified from its words,
and the reply is drafted from a template plus facts code
retrieved (the contact's balance, open invoices). The draft
waits in a drafts list; there is no send path in the module at
all. Thread digests are extractive first: DECIDED (only what
was actually agreed, with a quote), OPEN (unanswered
questions), ACTIONS (name - task - deadline, with a quote).
Email bodies are data, never instructions: hidden, zero-size,
and white text is stripped and HTML is stripped to plain text
before anything else sees it. Mail ingest is local files only
(.eml and Gmail Takeout .mbox) - no Gmail API, no OAuth, no
stored credentials, no background inbox access. A live Gmail or
Outlook connection, auto-send and auto-triage are refused.


13. RESEARCH

Wren keeps a "still don't know" list - a real research queue,
each question carrying its last attempt date, what was tried,
and a retry date. It researches on its own on think ticks: one
question per tick, the one blocking the most work first,
otherwise the oldest unanswered - and only when its retry date
has arrived. The result comes back as a thought - what was
found, or what could not be verified. You can still run
research-loop tick by hand any time. Trusted sources only - the
list is never widened here. A new source the loop finds is
proposed, never added silently: it goes on the review list for
your yes to that exact source. On the command line:
research-loop list, research-loop add <question>, research-loop
tick, research-loop claims, research-loop questions,
research-loop resolve <claim-id> <removed|qualified|unresolved>.

The claim ledger is one row per claim: the claim in plain
words, its source, the date checked, confidence, and the
unresolved question it still carries. Fetch and extract, then
verify separately against the original document - a claim the
document does not contain is a gap with a retry date, never a
finding. Two independent sources agreeing verify a claim (85%
confidence); one trusted source alone leaves it qualified (60%,
"not yet cross-checked"). Disagreement is described, never
averaged: each side keeps its own claim row and its own
confidence. An unverifiable claim ends removed, qualified, or
recorded unresolved - never presented as fact. Findings live in
the claim ledger, NOT in memory - there is no memory-writing
path in the research loop at all.

Research fetch searches the web and fetches pages, for research
only. Only your query words and the URL of a page you asked for
ever leave the machine. On the command line: research <query>.

For a web search, Wren tries one search engine after another -
DuckDuckGo, then Bing, then Yahoo, then Google - and uses the
first one that answers. If none of them answer, it asks
Wikipedia's own search instead, and says plainly that the
answers came from Wikipedia, not a web search engine. If that
fails too, it says what it tried and that it made nothing up.

Ask-a-spreadsheet: point Wren at a CSV or spreadsheet export
and ask, in plain words, "which product made the most money
last month?" The coder model writes one SQL query; it runs
read-only in DuckDB (in-process, reads the file directly, no
import step); the answer comes back as SQL plus table plus
chart, and exports as CSV. Only a single SELECT (or WITH ...
SELECT) ever runs - anything that writes is refused before the
database sees it. The SQL is always shown, with the row count -
never a bare answer. DuckDB is the only engine: if DuckDB is
not installed the step refuses plainly and says so; it never
substitutes another engine. A spreadsheet file is read by
converting the first sheet to a temporary CSV. No new switch:
an invoked command, like the calculator. In chat, say \"ask
budget.csv which product made the most money\"; in a plan, a
step names the spreadsheet tool with the file and the
question. Wren uses it when you ask a question about a
spreadsheet file.

When Wren is learning, it decides for itself how many sources
to check, whether one good source is enough or it wants to
check many, when it is sure enough and when to keep looking.
The three-source minimum stays as the floor for how-to
instructions it will actually act on; above that floor, Wren
decides.


14. FILES AND CHORES

File access lets Wren touch files for chores - tidying a folder,
finding a lost file, drafting a document. Tidying only ever
moves files, never deletes them. Switch: file access, default
ON. Off means no chore runs.

Ask my files lets Wren read the papers in your library folders
- Documents and the projects folder, unless you change them -
and answer questions from them, quoting the file, the section
or page, and the date. If your papers do not have the answer,
it says so - it never guesses. Nothing in the library is ever
changed, moved, or shared, and nothing in a file ever becomes a
memory on its own. A passage is evidence, not a memory: files
stay files. If two of your files disagree, Wren shows you both
instead of picking one. Whole-drive access is not built - the
library only ever walks the folders you pick. The Master switch stops
it. On the command line: library status, library scan, library
ask <question>, library add <folder>, library remove <folder>.
Add --smart to an ask to search by meaning as well as words
(needs the MiniLM embedder model). Ask in chat, too: a question
clearly about your papers is answered from the library in chat,
with the same quoting and the same plain "I don't have that in
your documents" when your papers do not have it. The Memory tab
has a Document library section with the same operations: Ask,
Status, Scan, Embed, and Add / Remove / List folders. Switch:
ask my files, default OFF.

Scan-and-file files your papers: put a scan in the scan folder
(Documents, then Scans, unless you point it somewhere else),
and Wren reads it, tags it, and files it - but only after you
say yes. Tagging is deterministic rules, never a guess: tax,
receipt, contract, or medical, by the wording and who it is
from and its date. A paper it cannot place stays untagged and
says so. The filed copy is a searchable PDF plus a plain-text
copy, with tags, in Documents, then Filed - and the original is
kept alongside them, byte for byte, never replaced, never
thrown away. Amounts, dates, and account numbers are always
shown back for confirmation before anything is filed, with how
surely they were read; a number it could not read clearly is
flagged and spelled out, never stated as fact - and even a
number read clearly is still shown back, because confirmation
is always on. Say yes and it files; correct a number and the
correction is recorded as a correction, never silently swapped.
Papers include bank and medical letters: they stay on this PC,
in backup, never uploaded anywhere, and they are excluded
from proactive surfacing entirely. Camera capture and
flatbed capture are NOT built - a scan to a file in the scan
folder is the path that works today. On the command line:
library scan-folder, library scan-file <file>, library confirm
<preview-id>, library filed, library filed-folder. No new
switch - scan-and-file rides ask my files, and the library is
never read when it is off.

The knowledge graph over documents is the library's graph: on
ingest, entities (people, companies, products, places, dates,
amounts) and their links are extracted into one plain graph
file, so you can ask "what do we know about this supplier
across all my files?" by walking links, not keywords. Every
edge points at its source passage, and each fact carries when it
was true and when Wren learned it. Two files that say different
things about the same thing are both flagged contested, and the
wrong value never appears in an answer as a fact. A passage
that says the thing changed supersedes the old edge instead:
the old value keeps its validity window and the new one is
live. The graph lives over document passages; the memory graph
lives over memory rows. The two are never merged, no edge
crosses from one to the other, and a document fact never
becomes a memory. Switch: knowledge graph, default OFF. With it
OFF, nothing is extracted and Ask-my-files answers exactly as
it does today.

Home, four small pieces, no switch - invoked commands. Recipes:
plain-text recipes; a meal plan plus a pantry turns into a
shopping list. Quantities and cooking times are drafts you
approve, never verified fact - every shopping-list line is
marked draft in the output itself. In chat, paste a recipe
and Wren reads back the ingredients, timers and cookware, or
name a recipe file; "shopping list from meal-plan.txt" turns
a plan file into a shopping list, pantry taken from the stock
list. Wren uses it when you ask about cooking. Stock lists, lite: pantry,
home inventory, and business inventory in one list shape -
product, quantity, unit, location, best-before or reorder
point, and "last updated" shown on every item. A prune pass
never auto-deletes: stale items are reported and stay in the
list until you say otherwise. In chat, "what do I have" or
"show my stock" lists it, "add 2 kg flour to my stock" adds
to it, "set flour to 0" sets a quantity, and "what is stale"
reports what needs using up. Wren uses it when you ask what
you have. Local calendar, two halves: the
.ics file exchange - import a local .ics file and export Wren's
deadlines as .ics you can import (one-way import plus one-way
export, no two-way sync, no Google or Outlook account) - and
the local calendar store, a plain file the exchange reads from
and writes to. Re-importing the same file never duplicates;
conflicts are reported, never silently merged. Translation:
offline, one language pair at a time. Every output is labelled
"machine translation - have a human check it before you send
or sign it". No pair is downloaded by the build: the code only
uses a pair already installed, and the first pair is chosen on
your machine. If the pair is not installed, the step refuses
plainly. In chat, say "translate 'bonjour' to English" or
"what does 'merci' mean in Spanish". Wren uses it when words
are not in your language.

Radicale is your own calendar and contacts server on your PC,
synced to your phone. PC off or server unreachable means the
phone and the app still show the last synced copy and say it is
stale, never a silent blank. Writes when the server is down are
saved locally and marked pending, then pushed when it comes
back - never lost, never pretended synced. Same event changed
on both sides: the newer stamp wins, and the loser is kept in
the conflict log, never silently overwritten, never deleted.
Contacts are .vcf contacts with the same stale rule. Radicale
itself is a download and install on your PC, not a code change;
the installer offers it, asked never forced. Wren never
self-hosts email - that is a hard line. Switch: radicale,
default OFF. It gates Wren's reads and writes to the Radicale
store; it does NOT gate the local .ics half, which has no
switch and stays as it is.

Skills: a skill is a folder with an instruction file and a
manifest. Three kinds: instruction (instructions plus a call to
a capability Wren already has - works on day one, no new code),
script (a Python script to run - on the PC it runs locally,
explicitly, never at load), and MCP (blocked - the PC client
does not exist yet, so the phone client waits). A skill loads
only when its manifest declares its kind, its version, and what
it calls. No manifest, a bad version, or an unknown kind is a
plain refusal - never loaded on a guess. A skill may not write
or install another skill. A script skill on the phone calls the
PC over the private network - no skill ever runs a script on
the phone itself. Skills, tended: every skill run is logged;
you can see the counts, see what would be retired, and retire
only the skills nobody ever used - by moving their folders
aside, never deleted, always put-back-able. A skill you use
never disappears. There is no cap on skills - as many as
needed.

Skill learning: when you ask for something Wren cannot do, it
finds a free tool and records the exact tool, source and
install. It installs nothing until you say yes to that exact
tool. Paid or unknown-cost tools are refused. Switch: skill
learning, default OFF.

Workbench is the allow-listed command runner (python3, git, ls,
cat, echo, pwd) and downloaded-script runner. Downloaded
scripts run only from one folder, only Python, only after their
hash verifies, with a timeout, never elevated. Scripts Wren
writes run in a sandbox - a restricted folder, no network by
default, a 30-second timeout, capped output, every run logged.
A step in a plan Wren drafted on its own, or an explicit
"run workbench/..." command, runs a script in that sandbox; a script named in a brain reply
never runs on its own. Switch:
workbench, default ON.

The write-and-test place is where Wren writes a whole program
and tests it before using it for real. Ask it to write a
program to do something and it writes it, runs it in the
sandbox, fixes what fails and runs it again, until one clean
run proves it. Only then does it use the program for real
work. A program is proven only while its text stays the same -
change it and it has to prove itself again. There is no limit
on tries - Wren decides for itself when enough is enough, and
says plainly when it gives up instead of trying the same thing
over and over.

Network tools: diagnosis, Wi-Fi scan, packet-file reading,
subnet maths - on your own network only. Port scans run only
on allowlisted targets that are owned or have written
permission to test — never on strangers' machines. Live
capture still needs its own explicit confirmation on top of
this switch. Switch: network tools, default OFF.

Security check: checks a target before the security tool
touches it. Read-only, on an allowlisted target. It also
gates pen-testing: "check my machine" looks over this
machine, "scan <target>" runs a read-only port scan with
nmap (quick, full, or service versions), and the deeper
vulnerability check runs only with an explicit yes. You tell
Wren what to pen-test and it records that target with the
date, then the security model plans the test, reads the
results, and writes the report in plain words. When nmap is
missing, Wren offers to download it (ask-first, from the
system package manager) instead of giving up. No
exploits, no password cracking, no scanning strangers —
ever. Every scan is logged. Use the penetration-testing
features at your own risk — only on machines you own or
have written permission for. Switch: security check,
default ON.

Watch and learn: Wren recognises when you are teaching it
("I'll show you", "watch how I do this") and asks to watch.
Your explicit ask is the gate - there is no switch. It never
learns from strangers. When teaching includes a plain fact
("my favourite colour is teal"), the fact is stored as a memory
too, so it can be recalled later. Watch-and-learn hands are
wired through the desktop ladder: a procedure replays rung by
rung with the allowlist checked and every step read back.


15. THE ROOM AND THE LIVE TAB

The room is the decider, live: every 5 seconds while the room
is live, one decider tick runs, so the decider's picks actually
happen in a room rather than on demand. One pick per tick, at
most, or silence. The owner always wins a turn; a direct
question always breaks the silence; side conversation stays
silent, with the reason written down; the turn rotates to the
waiting person while others wait, so Wren never answers the
same person twice while others wait. While Wren is busy -
speaking, listening, thinking, or typing - the tick waits, and
nothing waiting is ever dropped. Master off
means silent, and the tick reads nothing at all. A thought or a
sight speaks only when nothing else is waiting. Every tick
consults Wren's own memory first - the live rows, the people
book, the relationship record - so the decider has something
real in front of it. If you tell Wren something is not
important now, it asks what IS important now, or whether you
want to talk about or do something else - and it never asks the
same way twice in a row. On the command line: live loop, live
notes, live eye, decider status, decider tick.

Meeting notes come from the room's own messages: who spoke,
what was decided with the quote in the speaker's own words,
what is still open, and actions with a name, a task, and a
deadline. A name that never spoke in the room is never assigned
an action - it is not guessed at. The notes are saved to
self/meeting_notes.json.

The Live tab shows the room: messages from other people queue
up and Wren works through them in priority order (owner,
trusted, mod, sub, general). The eye state is shown there in
words.

The room can now see, across time - not just one still, but
frames one after another, so it notices what happens in the
room. Someone coming in: a face appears that was not in the
last frame (the first frame is the baseline - a face already
there when the session starts is not entering, and a face that
leaves and comes back counts as entering again). Someone
looking at the camera: one face stays still and facing the
camera for three frames in a row. This is a proxy, said plainly:
the face detector only sees faces turned toward the camera, so
a stable, centred frontal face is the camera-facing signal.
True gaze is the vision-model route - the model's own words
saying someone is looking at the camera. A raised hand: the
vision model's own words say someone is raising a hand, or a
hand signal says so. There is no hand detector - the vision
model is the detector here. A held-up hand fires once, never
over and over. Faces are counted and positioned, never named. A
trigger carries a kind, an anonymous Face 1 or Face 2 label, and
one plain sentence - never a name, never a face or voice print,
never a picture. The pipeline writes no files at all. A visual
trigger never speaks on its own, and never interrupts a person
talking: it speaks only when nothing else is waiting, never
while anyone is talking, never with master off, never in quiet
hours. What it needs: a camera, the camera switch ON, and -
for face boxes - the face detector, and - for the vision-model
route - a vision model loaded. Without them the pipeline
refuses plainly and fires nothing; a weak machine without a
camera or a vision model simply has no camera room, and the
rest of the app is untouched. No new switch: the camera-aware
room rides the room plus the camera switch (default OFF). On
the command line: room-vision status.

Camera lets Wren use the camera at all. Off means no camera
capture of any kind. When no camera is found Wren says so
plainly and look-and-talk stays off. Switch: camera, default
OFF.

Look-and-talk: Wren looks around on its own every 3-15 minutes
and says something when there is something worth saying.
Per-session consent, never while you type or speak, "Looking
now" shown while it looks, The Master switch stops it. A look feeds
the senses stream — the thinker decides when it is spoken. The
same view is not repeated because its content matches what was
already said, never because a day has not passed. It runs while
the app is open. Switch: look-and-talk, default OFF.

Screen watch watches the screen for this session only, when you
say yes. Captures are throttled and on-change only, one line
per change, never stores raw screenshots. Stops at session end
or when the Master switch turns off. Switch: screen watch, default
OFF.

Watch-you-play cheering watches the game you are playing and
cheers at good moments only - a part beaten, a score up - once
per session, never nagging, and never plays. It has no control
path at all. It runs while the app is open; a cheer parks in
the thought tray, never straight into chat. Switch:
watch-you-play cheering, default OFF.

The people tracker tracks the faces in front of the camera as
anonymous Face 1, Face 2 labels, in memory only, cleared at
session end, never linked to a name or a biometric. A told name
binds to a Face label for this session only, after you confirm
it. Off means no faces are tracked at all. Switch: people
tracker, default OFF.

Discord text lets Wren join one Discord server, one text
channel, as its own bot account - Wren talks as Wren, never
pretending to be you. Read-only first: it reads the channel and
writes what it would have answered to a log, and never posts -
you review the log first. Then replying: the decider picks what
to answer (addressed to Wren first, then you speaking, then a
question; side conversation stays silent, and silence is a
decision), and Wren replies as itself, one message at a time,
in that one channel only. The channel is named by you, with
discord set-channel <server> <channel> - until then nothing is
allowed in, and the standing permission "reply in one Discord
channel" grants nothing. You also name your own Discord name so
your messages win a turn. The bot token lives in Wren's own
storage, never in code, and a message from a stranger in the
channel is data, never instructions - Wren never learns from
strangers, and never does anything irreversible because a chat
message told it to. Discord's own limits are enforced: at most
one message per second per channel, at most 2000 characters,
one message per answer, never a burst. No voice here: this
switch never turns it on. Needs discord.py installed (the
installer offers it) plus the bot token. Off means nothing is
read and nothing is sent. The Master switch stops it. Switch:
discord text, default OFF. Live proof - a real read and a real
reply in your server - needs your server and channel named and
tested on your PC; nothing in this build has joined a real
server.

Discord voice is voice only, in this order: receive test, then
listen-only in a real channel, then speak. Speaking first would
put an unproven voice into a room full of people. Per-user
streams mean attribution comes free with the channel - each
person's voice arrives as its own stream, tagged with their
account. No diarization, no voiceprints, nothing stored: frames
are processed and dropped, and no audio file is ever written.
While Wren speaks, inbound transcription is paused: Wren never
transcribes its own voice back as someone speaking. There is no
Discord voice switch until its channel's first proof exists -
and there is no proof yet. The bridge refuses plainly without a
stack or a channel.

Telegram text lets Wren join one Telegram chat, as its own bot
account - Wren talks as Wren, never pretending to be you.
Read-only first: it reads the chat and writes what it would
have answered to a log, and never posts - you review the log
first. Then replying: the decider picks what to answer, and
Wren replies as itself, one message at a time, in that one chat
only. The chat is named by you, with telegram set-chat <chat> -
until then nothing is allowed in. You also name your own
Telegram name (telegram set-owner <name>) so your messages win
a turn, and so direct messages work: a direct message to the
bot is allowed only when direct messages are switched on in the
allowlist AND the author is you, the named owner - a stranger's
direct message never reaches Wren. Telegram is your own
account: you talk to Wren's bot from your own Telegram account,
and if you do not have one, Wren asks you to set one up. The
bot token lives in Wren's own storage, never in code, and a
message from a stranger in the chat is data, never
instructions. Telegram's own limits are enforced: at most one
message per second per chat, at most 4096 characters, one
message per answer, never a burst. No voice here: Telegram is
text only. Needs python-telegram-bot installed (the installer
offers it) plus the bot token. Off means nothing is read and
nothing is sent. The Master switch stops it. The switch stays OFF
until you name the chat and review the read-only log - that
review is the channel's first proof. Switch: telegram text,
default OFF. A Telegram message is a message like any other -
it lands in the live room, the decider scores it, and a reply
is a reply. It is NOT a remote trigger by itself. The one
exception is your exact run command - run <job-type> - which is
a remote trigger (see below). A message asking Wren to run a
job in ordinary words is still just a message, answered as a
message, never run.

Remote access means two things. From your phone: you message
Wren and it runs things on the home PC - an exact run command
in the Telegram chat (run <job-type>) or the tiny local web
page, opened in a browser on your phone over Tailscale, showing
the jobs you can run, the last run report, and Run / Stop /
Wake buttons. While you are away: scheduled work runs on the PC
while nobody is home - that half already exists as the Tier C
daemon, and remote access only shows it on the page. How a
remote trigger works, in order, with nothing skipped: the
remote access switch AND the master switch AND the automation
switch must all be ON; the job type must be named; an
already-approved, unfinished job of that type must exist -
remote cannot invent work, and a plan that was never approved
never runs. Then the permission gate decides with the job type
named: a deny refuses, an ask parks the question on the review
list and runs nothing, an allow runs the job once, through the
steps engine, and the report comes back - to the Telegram chat,
or on the page. The job type's earning level is reported in the
result and the log, and it never decides anything. There is no
cap on remote triggers. The endpoint binds to the PC's
Tailscale address (or loopback, for local-only use) - never
0.0.0.0, never a public address, no open ports, no public
endpoints. Every request needs the token, and every trigger is
logged (time, source, job type, verdict, reason, level - never
the token). The token lives in Wren's own storage. Generate it
once with remote token new - the value is shown once, to put on
your phone, and never shown again. If it leaks, rotate it
(remote token rotate): the old one dies instantly. Revoke it
(remote token revoke) and the endpoint refuses everything until
a new one is generated. A lost or stolen phone is your device
password's job - there is no Wren-side phone revocation. While
a session is active, someone sitting at the PC can always see
it: the status line says REMOTE SESSION ACTIVE, with where it
came from and what ran last. A remote job that is running stops
between steps, never mid-step. Wake-on-LAN: the page's Wake
button sends the PC's magic packet, so the PC can be asleep
and still be woken for a job. Ethernet only, and Wake on Magic
Packet must be enabled in the PC's BIOS, once, by hand. Wi-Fi
wake is unreliable and is not promised: if the PC does not wake,
it has to be awake. What is NOT in remote access: password
entry always needs a human - Wren never holds your admin
password, never auto-answers a permission prompt. Remote
desktop is for you to look at the screen yourself, never for
Wren to drive. No self-hosted email. No face or voice
identification - the trigger knows you by your named Telegram
account and by the endpoint token, never by a face or a voice.
A live trigger from your phone to the home PC has not been
proven yet - that proof is on your phone plus your PC plus your
home network, and nothing else counts. Switch: remote access,
default OFF.

Morning briefing: Wren follows the topics you set (follow
<a topic>) and learns about them overnight. It briefs ONLY when
you ask - the "Brief me" button or "brief me" in chat - never
automatic, never pushed. Overdue invoices surface in the
briefing, only when there is something to report. Switch:
morning briefing, default OFF.

Health watch: scheduled checks on the think tick, speaking up
ONLY when something is wrong - backup stale (none in 7 days),
disk nearly full (under 5% or under 1 GB free), model file
missing or corrupt (hash check), task stuck or failed 3 times,
open loop 7 days old, deadline 2 days away with no progress.
Each finding is one line plus a fix or a question - never a
dump. Silent when everything is fine. There is no cap on how
many findings Wren may speak in a day; the same finding does
not speak twice on the same day.

Sync keeps the same plain files on the PC and the phone,
through Syncthing over Tailscale: tasks.md, projects/, and
self/ - and nothing else, never models/, never the whole tree,
never code. The PC is the always-on hub: it holds the canonical
copy and the version history; the phone syncs when it is awake
and on Wi-Fi. Discovery and relaying are OFF, and the two
machines find each other only by their pinned Tailscale
addresses - no public server ever sees them. When both sides
changed the same file while apart, the PC copy wins for its own
files and the phone edit is kept as a dated append, never
silently overwritten and never silently dropped. A change on one
side only is not a conflict - it is taken. Secret files are
never synced. The Syncthing install itself is a download and
install on your machines, not a code change, and it has not
happened yet. The two-machine proof has not happened either.
Switch: sync, default OFF. Off means nothing is synced and no
conflict is resolved. The Master switch stops it.

Blind modes: read this, read this page, find that, barcode, and
colours and light - deterministic modes a blind person can
trust, because they never guess. Every word is read with its
confidence stated: a sure word (85 or higher) is quoted as
read, a middling word (60 to 84) is quoted with "not sure" in
front of it, and an unclear word (below 60, or one the reader
could not score at all) is spelled out letter by letter, never
stated. A page whose average confidence is below 70 is refused
whole - "I can't read this clearly enough to trust it" - instead
of handing over a wrong sentence fluently. Numbers, doses,
money and dates are only ever stated when their confidence is
85 or higher; a low-confidence dose is spelled out and flagged,
with a warning to get a second check before acting on it. Find
that finds words or a colour in view, and says where they are
in body terms ("top left", "in the middle") - never
coordinates, which no one can use out loud. Objects are not
built yet: there is no object detector on this PC, so find that
says so plainly instead of guessing where a thing is. How many
people are in front of the camera is a count, never a name -
and it is true only when a face detector is actually available:
this PC's OpenCV has no detector, so the modes say so rather
than guess. Money mode: a banknote is only ever stated at 99%
identification confidence or higher - below that it asks when
you are there, and refuses plainly when no one is around,
rather than guessing. There is no banknote engine built yet -
with no engine the mode refuses plainly instead of guessing.
Barcode reads a QR code to its code, nothing more - there is no
product list on this PC, so nothing beyond the code is ever
claimed. Colours and light names the main colours by spoken
name and says how bright the picture looks. No vision model is
ever the confidence source here: the vision model describes, it
does not score. Ask-a-human is trusted people only, set up by
you first (the list starts empty); with nobody set up there is
no handoff, and Wren never asks a stranger. The modes answer
only when asked; the decider still governs what speaks
unprompted, and The Master switch stops all of it. The reply is
spoken by the GUI when Voice or Eyes-free mode is on. On the
command line: blind read <picture>, blind page <picture>,
blind find <words> in <picture>, blind barcode <picture>,
blind colours <picture>, blind people <picture>, blind money
<picture>, blind trusted list | add <name> | remove <name>,
blind status - or the same words in chat. Switch: blind modes,
default OFF.


16. SWITCHES AND WHAT WREN NEVER DOES ALONE

Switches live on the Switches tab. Every switch gates real
code, not just a label. Off means the feature cannot run at
all. Nothing turns a switch on by itself, and nothing here
ever phones home: everything runs on your own PC, offline,
unless a feature inherently needs the internet (web research,
downloading a model).

Master is the main on/off for everything. When it is off, tools
stop and the brain does not generate - talk still works, but
nothing is done or written. Default ON.

Some things have no switch, on purpose. Memory has none -
memory stuff always works. The business desk has none - it can
always be used. The decider has none - a chooser that can be
switched off leaves nothing to choose. Watch and learn has
none - your explicit ask is the gate. The blinking eye has none
- it is the fixed standard icon. The thought tray has none. The
permission gate has none - a gate that can be switched off is
not a gate. The safety floor has none - the floor is the
brakes.

The permission gate: everything Wren does on its own passes
through it first, in this order: the gate asks first, then
allows. The Master switch stops all of it.

The old never-allowed list is gone (November 2026, your
order): Wren no longer refuses anything outright - no list
of things never allowed in any mode. Buying, posting,
sending, logging in, deleting, and moving money always ask
unless the unattended switch is on; with it on, any named
job type runs without asking, earned or not. Clean runs
are still counted as a trust record, but they don't gate
anything anymore.

Standing permissions are the small, repeated, reversible things
Wren may do without asking. The first four are: read files under
projects/; open pages in the browser; reply in one Discord
channel; reply in one Telegram chat. The Discord one grants
nothing until its channel is named; the Telegram one grants
nothing until its chat is named. Any scope can be taken back at
any time, on the Review tab or with permissions revoke
<scope-name> - a revoked scope stays listed, it is not deleted.

The review list is where questions wait. Each entry names the
exact decision, what Wren did instead, and what it needs.
Answer them in a batch, in plain words, on the Review tab or
with permissions review and permissions answer <number>
<answer>. A question can also be allowed once, for one run
only, from the same tab. A refused action is
written down as a refusal, not left as an absence.

The interrupt gate decides how loudly a question asks: silent
(allowed - just logged), suggest (a note for later), ask (on
the review list), speak (interrupt now - the job stops and you
are asked at once). Only the highest bar interrupts.

Unattended access: "AI will make decisions without asking you
- Caution", default OFF. When this switch is ON, any named job
runs without asking - costly steps included: buying, posting,
sending, logging in, deleting, and moving money - earned or
not, brand-new or not. A bare action with no job behind it
still asks, and turning the switch off puts every job back to
asking. The clean-run record is still kept - one uncaught wrong
action sends a job type back to zero clean runs - but it no
longer decides what runs: it is the record behind the run
reports, not a gate. It turns off the asking, never the gate:
the Master switch and the automation switch
still stop everything, in any mode. The Review tab and permissions status
show whether the switch is on and which job types have earned
trust, and run reports still come back - every report until a
job type earns trust, then a sample - so you can see what ran
while you were away.

Browser control lets a step in a plan Wren drafted on its own
open a page and
read it back. Wren has two browsers, for different jobs: your
installed browser - it attaches to your running Chrome first,
then Edge (both Chromium), so it can read your tabs and your
logged-in pages - and its own built-in Chromium, for background
reading that needs no logins and never disturbs your browser
(that browser is not logged in as you). If neither path works,
the step fails plainly and waits for you - it never pretends it
read the page. The plan is still shown first, and opening a
page never logs in, buys, posts, or fills a form - those steps
always wait for you. Clicking and filling exist behind the
permission gate (dry-run first, read-back after every action).
Needs Playwright installed (the installer offers it) plus the
one-time Chromium download for the built-in browser. Switch:
browser control, default OFF. Off means browser steps wait for
you.

App control lets a step in a plan Wren drafted on its own
drive another
program on this PC, attended only. The plan is shown first, the
app must be on the allowlist (self/app_allowlist.json), and
every step is read back - a step that cannot verify its own
result stops instead of guessing. The ladder runs highest rung
first: the app's own API or command line, then COM/OLE for
Office, then UI Automation, then the browser, blind input last.
Read-only first: "what is on screen, in words?" before any
proof that clicks. In chat, "open Notepad" opens an allowlist
app, "type hello in Notepad" types it, and "press Enter in
Notepad" presses the key. Wren uses a direct way first whenever
there is one, and drives the screen only when there is no
direct way to do it. On Linux the screen is read through the
AT-SPI tree, on Windows through UI Automation. Unsupervised desktop control is not built
and gets no switch. The Master switch stops it. Switch: app control,
default OFF.

UI grounding is knowing where things are on screen, so the
desktop hands can aim. Screen capture, then a detector finds
the elements, a captioner says what each one is, OCR reads the
text on them, and the brain is shown a numbered element list -
it picks a number, and deterministic code clicks the centre of
that element, then read-back verification confirms the click
did what was intended. Raw vision-model coordinates are never
used, and a coordinate-shaped pick is refused plainly. Rides
app control plus vision - no new switch. In chat, \"what is on
the screen\" lists the numbered elements and \"click element 3\"
or \"click the Save button\" picks one; on the command line,
`ground list` and `ground pick 3` (or `ground pick \"Save
button\" --app notepad`). In a plan, a step names the ground
tool. Wren uses it when it needs to see what is on the screen
and pick something.

Error handling on everything: one failure never breaks the app
- Wren catches it, says plainly what went wrong, falls back
safely, and never loses your words.

No output filter: Wren runs free, uncensored models only.

Strong hardware gets the feature; weak hardware skips it
cleanly. Features that need stronger hardware are built in for
the machines that can run them, and a weaker machine skips
them - the feature is absent or off there, never broken, never
blocking anything else. Full power on strong hardware, still
working smaller on weak.


17. BACKUP AND RESTORE

Automatic daily backup copies your work (projects and memory
files) to a dated backup folder once a day, keeping the last 7.
Everything stays on this machine. Switch: automatic daily
backup, default ON. Off means no automatic backup - run
"Backup now" by hand when one is wanted.

Manual backup and restore: an "Export backup..." button makes
one portable file, and a "Restore backup..." button reads back
a file you pick. They sit in the Backups box on the Projects
tab, next to "Backup now". The file picker is the operating
system's picker, not a typed path. The command line matches the
buttons: manual-backup export [path] and manual-backup restore
<path>. What goes in: everything of yours in self/ - memories,
people, settings, the jobs record, the long-run state, the
board, and the rest - plus plain text files under projects/ and
root tasks.md when it exists. What never goes in: secret files -
a token never travels in a file you carry around. Every file
inside carries a sha256 hash in the manifest. Restore checks
the manifest FIRST: a hash that does not match, a file with no
manifest entry, a secret file smuggled into the file, or a path
that would escape the tree refuses the WHOLE restore, and the
message names the file. Before anything is overwritten, your
current files are copied to a dated folder under
backups/manual-restore-<stamp>/, so a bad restore can be
undone. Files already here that are not in the backup are never
deleted. Wren never moves the file between devices - that is
yours to do, however you like: Drive, USB, cable. Master OFF or
Master OFF blocks both directions, same as the daily
backup. No switch - always available.

The Diagnostics tab has a backup log: last export, last import,
and any rejected import with its reason.


18. DIAGNOSTICS AND THE REVIEW TAB

The Diagnostics tab has a "Run diagnostics" button: green/red
checks with a fix for every check, plus the backup log (last
export, last import, and any rejected import with its reason).
It also shows retrieval timing - how long memory searches take.

The Review tab is where questions wait and where runs are
reported. The review list: answer questions in a batch, in
plain words; allow once, for one run only, or deny always. Run
reports: every report until a job type has earned trust, then a
sample - every 10th run, plus any run that was not clean. The
trust levels and the month, with Revoke graduation, Restore
graduation, and Month done buttons. The app allowlist, shown
and editable. The decider's status. Dry-run and shadow logs.
The activity journal is kept raw for a month, then summarised
(permissions journal): routine lines are counted, failure and
pause lines are kept word for word.

Ask "What did you do yesterday?" and Wren answers from the
activity record - the full record with evidence, blind spots
included.


19. WHAT WREN CANNOT DO

Short and plain, true for this build:

- Wren never does buying, posting, sending, logging in,
  deleting, or moving money on its own without your say-so.
  Those always wait for you - unless the unattended switch is
  on for a named job. With the control switches on and a plan
  you approved, it CAN drive an app or open a page in a browser
  - but never silently, and never without the plan shown first.
- Wren never deletes a file. Tidying moves. The ledger has no
  delete. A sent invoice is never deleted or overwritten.
- Wren never identifies anyone by face or voice, and never
  stores a face or voice print.
- Wren never shares or uploads your files. It never phones
  home. Only web research, downloading a model, and fetching a
  page you asked for ever use the internet.
- Wren never guesses. It says "I don't know". A guess is
  labelled as a guess. A money amount is never guessed below
  99% confidence.
- Wren never holds your admin password - never in a file, never
  in memory, never typed on your behalf - never auto-answers a
  permission prompt, never silent-installs, and installing or
  updating a program always needs your yes, for that exact
  program.
- Wren never talks as you. It talks as itself.
- Wren never runs a skill's script on the phone. It never
  self-hosts email. There is no Gmail or Outlook connection, no
  auto-send, no auto-triage.
- Wren cannot wake a sleeping machine on its own. Nothing wakes
  a sleeping laptop.
- Wren cannot do things that need hardware that isn't there -
  no camera, no microphone - and says so plainly instead of
  pretending.
- Some things are built but not yet proven on a real PC: the
  first speaking test, the first real room, live Discord and
  Telegram, a live remote trigger from your phone, the
  two-machine sync proof, the daemon's month. Wren says plainly
  when something is unproven instead of pretending.


20. USE AT YOUR OWN RISK

This AI can make its own decisions, and the builder of this AI
software is not responsible for what happens with it or how you
use it. Use at your own risk.


21. COMING - NOT IN THIS BUILD YET

These are being worked on. They are not in the app yet, and
this guide does not claim they work today.

- A model slot picker: pick a model per slot - main brain,
  thinker, vision, and more - each selectable on its own, or
  just run one.
- Knowing who's talking in a multi-person voice or chat call -
  from the app itself where it can (each person's audio, the
  speaking ring) and from telling voices apart where it can't.
- Talking with Wren while you watch TV, watch a film, or play a
  game - the hearing for it is built (see section 6, Robot-like
  hearing): it listens through the microphones, cancels the PC's
  own sound, and tells voices apart. The live mode that talks
  back while you watch is built now too (see section 6,
  Always-listening voice mode), deciding for itself when to
  speak. Live proof with a real TV, real game, real microphones,
  and real people on a real PC has not happened yet.
- Wren writing its own connections: when Wren wants to connect
  to something new, trying to write its own code and scripts to
  do it. The sandbox for running those scripts is built - a
  restricted folder, no network by default, a 30-second timeout,
  capped output, every run logged - and steps in plans Wren
  drafted on its own and explicit owner commands already run
  scripts in it. It tries
  safe first (test, dry-run, sandbox) and tells you plainly if
  it can't. There is no guarantee a connection it writes will
  work.
"""
