# Phase 2 Manual Smoke Test Script: Contacts & Recipient Safety

This manual smoke test script verifies contact resolution hierarchy, wake-word collision handling, fuzzy match safety, first-time recipient confirmation, and Gemini privacy boundaries without triggering real external messaging or calls.

---

## Prerequisites
- Working Directory: `D:\AI_Bujji\Bujji_AI`
- Python Virtual Environment: `backend\venv\Scripts\python.exe`
- Environment Variables: Run in PowerShell terminal

---

## Test Scenarios

### Scenario 1: Exact Canonical, Alias, and Relationship Resolution
**Objective**: Verify the contact resolver maps names, aliases, and kinship terms accurately.

**Command**:
```powershell
backend\venv\Scripts\python.exe -c "
import sys; sys.path.insert(0, 'backend')
from contacts.contact_resolver import contact_resolver

queries = ['Ravi', 'Annaya', 'brother', 'Amma', 'my mother', 'Nanna']
for q in queries:
    res = contact_resolver.resolve(q)
    print(f'Query: {q:<12} -> Resolved: {res.resolved} | Name: {res.contact.canonical_name:<8} | Match: {res.match_type}')
"
```

**Expected Output**:
```
Query: Ravi         -> Resolved: True | Name: Ravi     | Match: canonical
Query: Annaya       -> Resolved: True | Name: Ravi     | Match: alias
Query: brother      -> Resolved: True | Name: Ravi     | Match: relationship
Query: Amma         -> Resolved: True | Name: Amma     | Match: canonical
Query: my mother    -> Resolved: True | Name: Amma     | Match: relationship
Query: Nanna        -> Resolved: True | Name: Nanna    | Match: canonical
```

---

### Scenario 2: Fuzzy Matching Safety (Never Auto-Resolves)
**Objective**: Verify that typos and approximate queries NEVER send to an assumed contact, and always prompt the operator for clarification.

**Command**:
```powershell
backend\venv\Scripts\python.exe -c "
import sys; sys.path.insert(0, 'backend')
from contacts.contact_resolver import contact_resolver

res = contact_resolver.resolve('Ravvi')
print('Resolved:', res.resolved)
print('Status:  ', res.status)
print('Match:   ', res.match_type)
print('Prompt:  ', res.clarification_question)
"
```

**Expected Output**:
```
Resolved: False
Status:   ambiguous
Match:    fuzzy
Prompt:   Did you mean Ravi? Please confirm the recipient.
```

---

### Scenario 3: Wake-Word Collision Handling ("Bujji, call Bujji")
**Objective**: Verify that utterances where the contact name matches the wake word do not cause recursion, collision, or stripping failure.

**Command**:
```powershell
backend\venv\Scripts\python.exe -c "
import sys; sys.path.insert(0, 'backend')
from contacts.models import Contact
from contacts.contact_resolver import contact_resolver, strip_wake_word

# Add a contact named Bujji
contact_resolver.add_contact(Contact(canonical_name='Bujji', phone='9876543290', aliases=['Bujji Friend']))

utterance = 'Bujji, call Bujji'
has_wake, remainder = strip_wake_word(utterance)
print('Leading wake word stripped:', has_wake)
print('Remainder command:         ', remainder)

res = contact_resolver.resolve(remainder.replace('call ', '').strip())
print('Resolved target contact:   ', res.contact.canonical_name, 'at', res.contact.masked_phone())
"
```

**Expected Output**:
```
Leading wake word stripped: True
Remainder command:          call Bujji
Resolved target contact:    Bujji at +91 ******90
```

---

### Scenario 4: First-Time Recipient Confirmation Voice Prompt
**Objective**: Verify that a contact being messaged for the first time generates a single-sentence voice prompt ($\le 15$ words) with a masked phone number, and subsequent messages use a concise returning prompt.

**Command**:
```powershell
backend\venv\Scripts\python.exe -c "
import sys; sys.path.insert(0, 'backend')
from contacts.models import Contact
from contacts.contact_resolver import format_recipient_confirmation_prompt

c = Contact(canonical_name='Suresh', phone='9876543299', send_count=0)
prompt_1 = format_recipient_confirmation_prompt(c, action='message')
print('First-time prompt:    ', prompt_1)
print('Word count (<= 15):   ', len(prompt_1.split()))

# Simulate message sent
c.mark_sent()
prompt_2 = format_recipient_confirmation_prompt(c, action='message')
print('Returning user prompt:', prompt_2)
print('Word count (<= 15):   ', len(prompt_2.split()))
"
```

**Expected Output**:
```
First-time prompt:     First-time recipient Suresh at +91 ******99. Confirm send?
Word count (<= 15):    8
Returning user prompt: Confirm send message to Suresh?
Word count (<= 15):    5
```

---

### Scenario 5: Gemini Privacy Exclusion Boundary
**Objective**: Verify that long-term memories in `contacts` and `relationships` categories are filtered out from context sent to cloud LLMs.

**Command**:
```powershell
backend\venv\Scripts\python.exe -c "
import sys, tempfile, pathlib, os
sys.path.insert(0, 'backend')
from memory.long_term import LongTermMemory
from config.settings import settings
from unittest.mock import patch

with tempfile.TemporaryDirectory() as td:
    os.environ['BUJJI_DB_PATH'] = str(pathlib.Path(td) / 'mem.db')
    with patch('chromadb.PersistentClient', side_effect=Exception('off')):
        ltm = LongTermMemory(user_id='smoke_test')
        ltm.save_memory('fav_editor', 'VS Code', category='preference')
        ltm.save_memory('Annaya_phone', '+919876543210', category='contacts')
        ltm.save_memory('Annaya_rel', 'brother', category='relationships')

        context = ltm.load_context('tell me about Annaya and editor')
        print('Injected Context:\n', context)
        print('Contains contacts/phone:     ', '9876543210' in context)
        print('Contains relationships:      ', 'Annaya_rel' in context)
        ltm._conn.close()
"
```

**Expected Output**:
```
Injected Context:
 Things I know about you:
- [preference] fav_editor: VS Code
Contains contacts/phone:      False
Contains relationships:       False
```
