"""
Test Use Case Detection
========================

Tests for routing validation based on content type.
"""

from src.validation import UseCase, detect_use_case


# ═══════════════════════════════════════════════════════════
# MESSAGING USE CASE TESTS
# ═══════════════════════════════════════════════════════════

def test_detect_messaging_email():
    """Detect simple email as messaging."""
    query = "Write an email to the team about project status"
    draft = """Hi Team,

Quick update on the project:
• Milestone 1 complete
• Working on Milestone 2
• On track for delivery

Let me know if questions!
"""

    assert detect_use_case(query, draft) == UseCase.MESSAGING


def test_detect_messaging_document():
    """Detect document as messaging."""
    query = "Write meeting notes"
    draft = """Meeting Notes - 2026-09-02

Attendees: Alice, Bob, Charlie

Discussion:
- Project timeline review
- Resource allocation
- Next steps

Action Items:
- Alice: Update documentation
- Bob: Review code changes
"""

    assert detect_use_case(query, draft) == UseCase.MESSAGING


# ═══════════════════════════════════════════════════════════
# CODING USE CASE TESTS
# ═══════════════════════════════════════════════════════════

def test_detect_coding_python():
    """Detect Python code as coding."""
    query = "Write a function to sort users by age"
    draft = """```python
def sort_users_by_age(users):
    \"\"\"Sort users by age in ascending order.\"\"\"
    return sorted(users, key=lambda u: u['age'])
```
"""

    assert detect_use_case(query, draft) == UseCase.CODING


def test_detect_coding_javascript():
    """Detect JavaScript code as coding."""
    query = "Create a React component for user list"
    draft = """```javascript
function UserList({ users }) {
  return (
    <div className="user-list">
      {users.map(user => (
        <div key={user.id}>{user.name}</div>
      ))}
    </div>
  );
}
```
"""

    assert detect_use_case(query, draft) == UseCase.CODING


def test_detect_coding_without_code_block():
    """Detect code without code block markers."""
    query = "Fix the login function"
    draft = """async function login(username, password) {
  const response = await fetch('/api/auth', {
    method: 'POST',
    body: JSON.stringify({ username, password })
  });
  return response.json();
}
"""

    assert detect_use_case(query, draft) == UseCase.CODING


def test_detect_coding_file_extension():
    """Detect code from file extension mention."""
    query = "Update the server.py file to add logging"
    draft = """Add the following to server.py:

import logging
logging.basicConfig(level=logging.INFO)
"""

    assert detect_use_case(query, draft) == UseCase.CODING




# ═══════════════════════════════════════════════════════════
# EDGE CASES
# ═══════════════════════════════════════════════════════════

def test_detect_code_in_email():
    """Code snippet in email should be detected as coding."""
    query = "Email Bob about the bug fix"
    draft = """Hi Bob,

I fixed the login bug. Here's the change:

```python
def login(username, password):
    if not username or not password:
        raise ValueError("Missing credentials")
    return authenticate(username, password)
```

Let me know if this works!
"""

    # Code block should dominate
    assert detect_use_case(query, draft) == UseCase.CODING


def test_detect_ambiguous_defaults_to_messaging():
    """Ambiguous content defaults to messaging."""
    query = "Help me understand this"
    draft = """This is a general explanation about something
without clear indicators of code.
"""

    assert detect_use_case(query, draft) == UseCase.MESSAGING
