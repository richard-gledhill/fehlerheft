# eval-corrections report

Matched precision is a lower bound: an unmatched suggestion may still be a correct correction that the data did not list. Mark each row below.

## gemma4:12b

- sentences: 98, errors: 0
- suggestions: 85, matched: 81, matched precision (lower bound): 95%
- recall: 81/86 expected mistakes found (94%)
- false positives on correct sentences: 0/20 (0%)
- recall article_gender: 12/12 (100%)
- recall case: 12/13 (92%)
- recall other: 5/5 (100%)
- recall perfekt_auxiliary: 10/11 (91%)
- recall prepositions: 8/8 (100%)
- recall spelling: 9/9 (100%)
- recall verb_conjugation: 11/11 (100%)
- recall vocabulary: 4/6 (67%)
- recall word_order: 10/11 (91%)
- total time: 85.5 s
- cold sentence (excluded below): 9024 ms
- per sentence (over 97 warm): median 812 ms, max 1435 ms
- estimated review time for 20 learner turns: 16.2 s

## gemma4:26b

- sentences: 98, errors: 0
- suggestions: 86, matched: 85, matched precision (lower bound): 99%
- recall: 85/86 expected mistakes found (99%)
- false positives on correct sentences: 0/20 (0%)
- recall article_gender: 12/12 (100%)
- recall case: 13/13 (100%)
- recall other: 5/5 (100%)
- recall perfekt_auxiliary: 11/11 (100%)
- recall prepositions: 8/8 (100%)
- recall spelling: 9/9 (100%)
- recall verb_conjugation: 11/11 (100%)
- recall vocabulary: 6/6 (100%)
- recall word_order: 10/11 (91%)
- total time: 126.0 s
- cold sentence (excluded below): 16308 ms
- per sentence (over 97 warm): median 1112 ms, max 3232 ms
- estimated review time for 20 learner turns: 22.2 s

## gpt-oss:20b

- sentences: 98, errors: 0
- suggestions: 77, matched: 69, matched precision (lower bound): 90%
- recall: 69/86 expected mistakes found (80%)
- false positives on correct sentences: 2/20 (10%)
- recall article_gender: 11/12 (92%)
- recall case: 11/13 (85%)
- recall other: 4/5 (80%)
- recall perfekt_auxiliary: 10/11 (91%)
- recall prepositions: 5/8 (62%)
- recall spelling: 9/9 (100%)
- recall verb_conjugation: 10/11 (91%)
- recall vocabulary: 2/6 (33%)
- recall word_order: 7/11 (64%)
- total time: 103.6 s
- cold sentence (excluded below): 8688 ms
- per sentence (over 97 warm): median 961 ms, max 2415 ms
- estimated review time for 20 learner turns: 19.2 s

## Unmatched suggestions

| Model | Id | Sentence | Original -> corrected | Category | Explanation | Right? (y/n) |
| --- | --- | --- | --- | --- | --- | --- |
| gemma4:12b | ca-07 | Der Kuchen schmeckt mich. | mich -> gut | vocabulary | The verb 'schmecken' is used to say 'to taste' and is usually followed by an adjective like 'gut' (tastes good). It does not take a direct object like 'mich'. |  |
| gemma4:12b | pa-05 | Sie ist einen Brief geschrieben. | einen Brief -> einen Brief geschrieben | vocabulary | The sentence is missing the auxiliary verb 'hat'. In German, the Perfekt tense is formed with 'haben' or 'sein' plus the past participle. |  |
| gemma4:12b | vo-01 | Ich will Arzt bekommen. | Arzt bekommen -> zum Arzt gehen | vocabulary | In German, you don't 'get' a doctor. You 'go to' the doctor (zum Arzt gehen) or 'see' a doctor (einen Arzt aufsuchen). |  |
| gemma4:12b | tw-07 | Weil es hat geregnet, wir sind zu Hause geblieben. | wir sind zu Hause geblieben. -> blieben wir zu Hause. | word_order | When a sentence starts with a subordinate clause, the main clause must start with the verb (V2 rule). |  |
| gemma4:26b | wo-03 | Ich aufstehe um sieben Uhr. | Ich aufstehe -> Ich stehe auf | word_order | The verb 'aufstehen' is a separable verb. In a main clause, the prefix 'auf' goes to the end of the sentence or after the verb/object. |  |
| gpt-oss:20b | ca-01 | Ich habe ein Bruder. | ein Bruder -> mein Bruder | other | If you are talking about your own brother, you need a possessive pronoun like "mein" instead of the indefinite article "ein". |  |
| gpt-oss:20b | ag-04 | Das ist eine Hund. | eine Hund -> der Hund | article_gender | ‘Hund’ is a masculine noun, so it takes ‘der’ instead of ‘eine’. |  |
| gpt-oss:20b | ag-09 | Mein Handy ist kaputt, ich brauche eine neue Handy. | eine neue Handy -> ein neues Handy | case | The adjective must have the ending '-es' for a neuter noun in nominative singular. |  |
| gpt-oss:20b | pa-05 | Sie ist einen Brief geschrieben. | ist einen Brief geschrieben -> hat einen Brief geschrieben | word_order | In a main clause the verb comes in second position, so the auxiliary verb must come after the subject and before the past participle. |  |
| gpt-oss:20b | vo-01 | Ich will Arzt bekommen. | Arzt -> einen Arzt | article_gender | The noun 'Arzt' is masculine, so a masculine article is needed. In the accusative case, use 'einen'. |  |
| gpt-oss:20b | pr-08 | Wir treffen uns in Montag. | in -> am | prepositions | The preposition for days is 'am', not 'in'. |  |
| gpt-oss:20b | ok-02 | Wir sind den ganzen Tag zu Hause geblieben. | sind -> war | perfekt_auxiliary | For verbs that describe a state or a situation in the past, use the simple past (Präteritum). 'Bleiben' in the sense of 'stay' uses 'war' in past tense, not 'sind' in Perfekt. |  |
| gpt-oss:20b | ok-08 | Ich hab keine Ahnung. | hab -> habe | verb_conjugation | Use the full form 'habe' in written German; 'hab' is informal slang. |  |
