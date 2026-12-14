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

**Actor**:
Who did something in a **Session**: the **model** (the LLM deciding and calling tools), the **harness** (the agent's gate: mode, your rules and its classifier, letting each tool call through, asking you, or blocking it) or **you**. Every line of a **Wrap-up** names one.
_Avoid_: Agent (ambiguous between model and harness), participant

**Turn**:
One user message in a **Session** and everything the agent did until the next one.
_Avoid_: Round, step, exchange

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
What a **Session** did, or set by a branch prefix. From the files it changed and the tests it ran: **Implement** (code changed or tests run) or **Spec** (only docs changed). A Session that changed nothing is judged by the labeller: **Idea** (a new direction), **Investigate** (finding out why something fails) or **Question** (explaining or looking something up).
_Avoid_: Category, type, label

**Security finding**:
A place in a **Session** where a secret was handled or could leak, named by rule and location, never by value. Certain when it matches a known secret format, a secret file or a secret command; possible when it comes from a heuristic.
_Avoid_: Leak, alert, issue

**Security stage**:
How far a **Security finding** got: **Exposed** (the secret entered the model's context), **Sent** (it went into an outbound call), **Written** (into a file or a commit), **Surface** (a change that can expose secrets when it runs, such as CI, build or agent config) or **Attempted** (a call the harness blocked or you denied that would have reached one of the others).
_Avoid_: Severity, level

**Policy**:
The agent's permission rules, mode, sandbox, hooks and MCP servers as they stood when the **Session** ran, rebuilt from its settings files.
_Avoid_: Permissions (those are the decisions on single calls), settings

**Base**:
The commit a **Run** started from; the **Wrap-up**'s code changes are measured from Base to the last commit made in the **Session**.
_Avoid_: Start commit, parent
