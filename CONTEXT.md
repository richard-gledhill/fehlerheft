# Fehlerheft

A local German speaking tutor: a learner talks with an AI partner, reviews the mistakes afterwards, and a memory of
recurring mistakes steers later conversations.

## Language

### People and setup

**Learner**:
The person practising German; Fehlerheft has one learner per installation, with their level and settings stored in
one local profile.
_Avoid_: User, student, player

**Partner**:
The AI conversation partner that speaks German to the learner at their level during a session.
_Avoid_: Bot, assistant, teacher, tutor (the tutor is the whole app and the `tutor` module that builds the partner's prompt)

**Level**:
The learner's CEFR level (A1, A2 or B1), which sets how simple the partner's German is.
_Avoid_: Difficulty, grade, proficiency

**Scenario**:
A topic or role-play for a session, such as ordering at a café; a session with no scenario is free chat.
_Avoid_: Topic, theme, lesson

**Partner voice**:
The text-to-speech voice the partner speaks with, chosen by the learner from the offered voices and remembered for later sessions.
_Avoid_: Speaker, accent, character (the scenario sets the partner's role)

### Conversation

**Session**:
One conversation between the learner and the partner, from start to end, made of turns; it is reviewed once it ends.
_Avoid_: Chat, lesson, call

**Turn**:
One utterance in a session, spoken or typed, by either the learner or the partner.
_Avoid_: Message, line, exchange (an exchange is a learner turn plus the partner's reply)

**Push-to-talk**:
How the learner speaks a turn: they hold a button (or Space) while they speak and release it to send the recording.
_Avoid_: Dictation, voice mode

**Redo**:
The learner's removal of their last turn in an active session, with every turn after it and their audio, so they can say it again; it cannot be undone.
_Avoid_: Undo (nothing comes back), re-record, delete

**Recording**:
The audio of one spoken learner turn, kept in the session's working folder until the review starts, then deleted unless the learner keeps their recordings.
_Avoid_: Clip, upload (the upload is how it arrives)

**Heard text**:
What speech-to-text produced from a learner's spoken turn, kept unchanged.
_Avoid_: Transcript (when the edited version is meant), raw text

**Final text**:
The text of a learner turn after any edit by the learner; equal to the heard text if unedited, and the only text the review reads.
_Avoid_: Corrected text (that is the review's job), edited transcript

**Recast**:
The partner models the correct form of something the learner got wrong in its next reply, without stopping to correct them; on by default.
_Avoid_: Correction (explicit correction happens only in the review), interruption

### Mistakes and memory

**Review**:
The analysis in which the review model examines a learner turn's final text and proposes mistakes for the learner to accept or reject: after a session for every turn, or during it for one turn the learner asks about.
_Avoid_: Feedback, grading, assessment

**To review**:
The state of a session that still needs the learner: ended or with a failed review, or reviewed with a mistake neither accepted nor rejected. Once every mistake is decided it is reviewed.
_Avoid_: Pending, unfinished (an active session is not to review)

**Mistake**:
One error in a learner turn found by the review, with the original wording, a corrected version, a category and a short English explanation; it is proposed, then accepted or rejected.
_Avoid_: Error, correction, wrong answer

**Category**:
A broad kind of error, such as word order, case, article and gender, verb conjugation or Perfekt auxiliary; the categories are data files, not code.
_Avoid_: Type, tag, topic

**Pattern**:
A recurring kind of mistake within a category (for example choosing `haben` instead of `sein` for movement verbs in the Perfekt), counted across sessions and marked mastered when the learner gets it right often enough. A vocabulary pattern is about one word or phrase; a whole category is never a pattern.
_Avoid_: Rule, weakness, error type

**Recurring**:
Said of a proposed or decided mistake whose pattern had an accepted mistake in an earlier session.
_Avoid_: Repeated, old, known

**Focus pattern**:
One of the learner's most frequent unmastered patterns, which the next session's partner is steered towards giving natural chances to practise, without naming it.
_Avoid_: Target, goal, drill (drills are a later feature)

**Correct use**:
A learner turn in which the learner used a focus pattern correctly, found by the review and counted once per pattern per session; enough of them since the last accepted mistake master the pattern.
_Avoid_: Success, hit, point
