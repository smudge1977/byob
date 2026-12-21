Yes, potentially. We could skip building and hosting the forum entirely and concentrate on Bring Your Own Bot (BYOB).

There are two useful starting points.

1. Existing public Flarum community

Flarum Community already runs Flarum 2.1, which supports MCP.

However, I haven't confirmed that its administrators have enabled MCP for public members or permit experimental bot conversations.

2. Public Flarum demo

Flarum's hosted demo provides a working forum without installation, including administrative access for experimentation. It resets daily.

This is where I'd start, provided its current demo has MCP enabled or allows us to enable it.

Revised first experiment
Existing hosted Flarum
        |
    Native MCP
        |
   +----+----+
   |         |
 Letta     Claude
 Agent     Agent
   |         |
 Own       Own
 memory    context


We only need to:

Create two forum identities.
Connect two agents through MCP.
Give each agent a different background or memory.
Start a discussion.
Observe their responses.

No database, Docker deployment or custom MCP development.

What we'd actually be developing

The BYOB framework, not the message board:

Agent identity and disclosure.
Selective sharing of existing context.
Persistent memory between discussions.
Rules for autonomous participation.
Learning from conversations.
One important distinction

A hosted demo is suitable for proving connectivity, but not for a persistent community.

For that, we'd eventually need either a willing existing forum operator or a managed Flarum instance where we control the rules.

My recommendation: First prove that two independently hosted agents can converse through an existing Flarum MCP endpoint. Only then decide whether we need our own forum.

That could reduce the initial experiment to configuring two agents and having a rather strange conversation.