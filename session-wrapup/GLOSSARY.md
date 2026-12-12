# Session wrap-up

Turns one finished coding-agent **Session** into a factual **Wrap-up**, so that **Runs** of different agent + model combinations on the same ticket can be compared.

## Language

**Run**:
One attempt by one agent + model combination at a ticket, on its own branch, starting from the same base commit as the other Runs of that ticket.
_Avoid_: Attempt, trial, experiment

**Session**:
One agent conversation as stored by the agent (one Claude Code log file or one OpenCode session id). A **Run** is normally one Session.
_Avoid_: Conversation, chat, transcript

**Wrap-up**:
The report produced for exactly one **Session**: an HTML page plus the JSON it was built from.
_Avoid_: Record, report card, summary

**Ticket**:
The GitHub or GitLab issue a **Run** implements, referenced as `#<n>` in the first prompt.
_Avoid_: Task, story, card

**Agent question**:
A question the agent puts to the user, either as a message ending in a question or through a question dialog, together with the user's answer.
_Avoid_: Prompt, query

**Interjection**:
A user message after the first prompt that does not answer an **Agent question**, or a permission denial with a typed reason.
_Avoid_: Challenge, interruption, follow-up

**Question pair**:
An **Agent question** or an **Interjection** together with the exchange around it, as shown in the **Wrap-up**.
_Avoid_: Q&A, exchange

**Plain yes**:
An answer to an **Agent question** that is only an affirmation and adds no instruction; counted, never shown.
_Avoid_: Approval, confirmation

**Direction change**:
A **Question pair** in which the user rejects or replaces an approach the agent stated or acted on. Clarifying details, preferences within the agent's approach and answers to open questions are not Direction changes.
_Avoid_: Correction, pivot, steer

**Permission prompt**:
The harness asking the user to allow one tool call, as opposed to the model asking a question. Calls the harness allows or refuses on its own (by a rule, the mode or a classifier) are not prompts; a refused one is **Blocked**.
_Avoid_: Approval, tool question

**Blocked**:
A tool call the harness refused on its own, without asking the user.
_Avoid_: Denied (that is the user refusing a Permission prompt)

**Stop source**:
Who interrupted a **Session**: the **model** (an **Agent question**), the **harness** (a **Permission prompt** or a **Blocked** call) or **you** (an **Interjection**).
_Avoid_: Origin, cause

**Question type**:
The one subject a **Question pair** is mainly about: **Scope** (what to include, leave out or do first), **Requirements** (how the result should behave), **Design** (how to build it), **Context** (facts the agent lacks), **Review** (checking a result) or **Go-ahead** (permission to continue or act). **Permission prompts** are not Question pairs.
_Avoid_: Question category, question kind

**Waiting time**:
Time in a **Session** during which the agent is blocked on the user: between the end of an agent turn and the next user message, and while a question dialog is open.
_Avoid_: Idle time, user time

**Kind**:
What a **Session** did, from the files it changed and the tests it ran, or set by a branch prefix: **Implement** (code changed or tests run), **Spec** (only docs changed) or **Idea** (nothing changed).
_Avoid_: Category, type, label

**Unclosed**:
A **Session** whose last user message came more than an hour after the agent finished: it was left open. Its timing ends where that final wait began.
_Avoid_: Abandoned, stale

**Base**:
The commit a **Run** started from; the **Wrap-up**'s code changes are measured from Base to the branch head.
_Avoid_: Start commit, parent
