# Likho

Likho turns voice notes into text in the background, by the time the person asked for.

## Language

**Note**:
One recording the person sent, together with everything written from it.
_Avoid_: file, upload, item

**Run**:
One attempt to turn a Note into text with a chosen Language, Script and Quality. A Note can have several.
_Avoid_: job, task

**Transcript**:
The text a Run produced, with its timings and any hand edit.

**Quality**:
How accurate the person wants the text to be: Quick, Better or Best. It decides which model is used.
_Avoid_: tier, mode, speed

**Urgency**:
When the person needs the text: Now, within the Hour, or within the Day. It decides the order of work and never changes the Quality.
_Avoid_: priority, speed

**Due time**:
The moment a Run should be finished, set by its Urgency when the Run is requested. A target, not a promise.
_Avoid_: deadline, SLA

**Preview**:
A Quick Transcript shown while a Best Run is still waiting or working.
_Avoid_: draft

**Batch**:
The Runs sent to Kaggle together in one GPU session.

**Fallback**:
A different engine or model finishing a Run after the chosen one failed. The Transcript always says so.

**Hinglish**:
Hindi and English mixed in the same speech. It names the speech, not the Script.

**Script**:
The letters used to write Hindi words: Devanagari or Roman.
