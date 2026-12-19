# eval-corrections report

Matched precision is a lower bound: an unmatched suggestion may still be a correct correction that the data did not list. Mark each row below.

## mistral-small3.2:latest

- sentences: 98, errors: 0
- suggestions: 80, matched: 65, matched precision (lower bound): 81%
- recall: 65/86 expected mistakes found (76%)
- false positives on correct sentences: 1/20 (5%)
- recall article_gender: 11/12 (92%)
- recall case: 11/13 (85%)
- recall other: 5/5 (100%)
- recall perfekt_auxiliary: 3/11 (27%)
- recall prepositions: 6/8 (75%)
- recall spelling: 8/9 (89%)
- recall verb_conjugation: 10/11 (91%)
- recall vocabulary: 5/6 (83%)
- recall word_order: 6/11 (55%)
- total time: 625.3 s
- cold sentence (excluded below): 17018 ms
- per sentence (over 97 warm): median 6878 ms, max 15405 ms
- estimated review time for 20 learner turns: 137.6 s

## gpt-oss:20b

- sentences: 98, errors: 0
- suggestions: 82, matched: 75, matched precision (lower bound): 91%
- recall: 75/86 expected mistakes found (87%)
- false positives on correct sentences: 1/20 (5%)
- recall article_gender: 12/12 (100%)
- recall case: 11/13 (85%)
- recall other: 5/5 (100%)
- recall perfekt_auxiliary: 10/11 (91%)
- recall prepositions: 5/8 (62%)
- recall spelling: 9/9 (100%)
- recall verb_conjugation: 11/11 (100%)
- recall vocabulary: 4/6 (67%)
- recall word_order: 8/11 (73%)
- total time: 343.5 s
- cold sentence (excluded below): 37173 ms
- per sentence (over 97 warm): median 2585 ms, max 8499 ms
- estimated review time for 20 learner turns: 51.7 s

## gemma4:12b

- sentences: 98, errors: 0
- suggestions: 85, matched: 84, matched precision (lower bound): 99%
- recall: 84/86 expected mistakes found (98%)
- false positives on correct sentences: 0/20 (0%)
- recall article_gender: 12/12 (100%)
- recall case: 13/13 (100%)
- recall other: 5/5 (100%)
- recall perfekt_auxiliary: 11/11 (100%)
- recall prepositions: 8/8 (100%)
- recall spelling: 9/9 (100%)
- recall verb_conjugation: 11/11 (100%)
- recall vocabulary: 5/6 (83%)
- recall word_order: 10/11 (91%)
- total time: 452.2 s
- cold sentence (excluded below): 10218 ms
- per sentence (over 97 warm): median 3462 ms, max 17624 ms
- estimated review time for 20 learner turns: 69.2 s

## Unmatched suggestions

| Model | Id | Sentence | Original -> corrected | Category | Explanation | Right? (y/n) |
| --- | --- | --- | --- | --- | --- | --- |
| mistral-small3.2:latest | wo-02 | Ich lerne Deutsch, weil ich will in Berlin wohnen. | in Berlin wohnen -> in Berlin zu wohnen | other | To express purpose, use 'um ... zu' or 'damit' or 'weil' with an infinitive with 'zu'. |  |
| mistral-small3.2:latest | wo-03 | Ich aufstehe um sieben Uhr. | Ich aufstehe -> Ich stehe auf | word_order | The separable prefix 'auf' must be at the end of the sentence. |  |
| mistral-small3.2:latest | wo-04 | Ich habe gestern gesehen den Film. | gesehen den Film -> gesehen den Film. | word_order | In German, the direct object (den Film) comes before the past participle (gesehen) in perfect tense constructions. |  |
| mistral-small3.2:latest | ca-03 | Ich gebe ihn das Buch. | gebe ihn -> gebe es ihm | case | The pronoun 'ihn' is accusative. To say 'to him', use 'ihm' in the dative case. |  |
| mistral-small3.2:latest | ca-03 | Ich gebe ihn das Buch. | gebe -> gebe es | word_order | The indirect object 'ihm' must come before the direct object 'das Buch'. To do this, use 'es' before 'ihm'. |  |
| mistral-small3.2:latest | ag-09 | Mein Handy ist kaputt, ich brauche eine neue Handy. | neue Handy -> neues Handy | case | The adjective 'neue' must agree with the noun 'Handy' in case, number and gender. Here it needs the neuter nominative ending -s. |  |
| mistral-small3.2:latest | pa-04 | Ich bin heute viel gearbeitet. | viel gearbeitet -> viel gearbeitet habe | word_order | In a main clause the verb comes second, so after 'heute' the verb comes before the subject. |  |
| mistral-small3.2:latest | pa-09 | Wann hast du angekommen? | angekommen -> angekommen sein | perfekt_auxiliary | Verbs of movement from one place to another, like 'ankommen', form the Perfekt with 'sein'. |  |
| mistral-small3.2:latest | vo-06 | Wir haben im Restaurant gegessen und dann die Bill bezahlt. | die Bill -> die Rechnung | article_gender | The word 'Rechnung' is feminine, so it takes the article 'die'. |  |
| mistral-small3.2:latest | tw-01 | Gestern ich habe mit meine Mutter telefoniert. | Gestern ich habe -> Gestern habe ich | word_order | In a main clause the verb comes second, so after 'Gestern' the verb comes before the subject. |  |
| mistral-small3.2:latest | tw-04 | Wir sind im Park gespielt und haben Eis geesst. | gespielt -> gespielt haben | word_order | In German, the main verb in a perfect tense sentence comes at the end of the clause. |  |
| mistral-small3.2:latest | tw-05 | Mein Schwester arbeitet in ein Krankenhaus. | in ein -> in einem | case | The preposition 'in' requires the dative case, so you need 'einem' instead of 'ein'. |  |
| mistral-small3.2:latest | tw-07 | Weil es hat geregnet, wir sind zu Hause geblieben. | hat -> ist | perfekt_auxiliary | Verbs of weather, like 'regnen', form the Perfekt with 'sein'. |  |
| mistral-small3.2:latest | tw-08 | Am Montag ich muss zu der Arzt gehen. | Am Montag ich muss -> Am Montag muss ich | word_order | In a main clause the verb comes second, so after 'Am Montag' the verb comes before the subject. |  |
| mistral-small3.2:latest | ok-10 | Das Mädchen spielt mit seinem Hund. | seinem Hund -> ihrem Hund | case | The possessive pronoun must match the gender of the noun it refers to. 'Mädchen' is feminine, so 'seinem' is wrong. |  |
| gpt-oss:20b | ag-09 | Mein Handy ist kaputt, ich brauche eine neue Handy. | eine -> ein | article_gender | The noun 'Handy' is neuter, so the correct indefinite article is 'ein', not 'eine'. |  |
| gpt-oss:20b | vo-01 | Ich will Arzt bekommen. | Arzt -> einen Arzt | article_gender | The noun 'Arzt' needs the accusative article 'einen' because it is the object of 'bekommen'. |  |
| gpt-oss:20b | tw-01 | Gestern ich habe mit meine Mutter telefoniert. | Gestern ich habe -> Gestern habe ich | word_order | In a main clause the verb comes in second place, so after 'Gestern' the verb must come before the subject. |  |
| gpt-oss:20b | tw-01 | Gestern ich habe mit meine Mutter telefoniert. | meine -> meiner | case | After the preposition 'mit' the noun must be in dative case. For feminine, 'meine' becomes 'meiner'. |  |
| gpt-oss:20b | tw-02 | Ich habe mit der Zug nach Wien gefahren. | der -> dem | case | With the preposition 'mit', the noun must be in the dative case. For the masculine noun 'Zug', the dative article is 'dem'. |  |
| gpt-oss:20b | tw-08 | Am Montag ich muss zu der Arzt gehen. | Am Montag ich muss -> Am Montag muss ich | word_order | In German main clauses the finite verb comes in second position. After 'Am Montag' the verb 'muss' must come before the subject 'ich'. |  |
| gpt-oss:20b | ok-10 | Das Mädchen spielt mit seinem Hund. | seinem Hund -> ihrem Hund | other | The possessive pronoun must match the gender of the possessor. For the neuter 'Mädchen', the correct pronoun is 'ihr', and in dative masculine it becomes 'ihrem'. |  |
| gemma4:12b | tw-01 | Gestern ich habe mit meine Mutter telefoniert. | Gestern ich habe -> Gestern habe ich | word_order | In a main clause, the conjugated verb must be in the second position. Since 'Gestern' is the first element, the verb 'habe' must come before the subject 'ich'. |  |
