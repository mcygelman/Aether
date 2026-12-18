# Can an agent keep a lesson as the project fades?

Before a deployment, test the rollback plan. That advice may still matter long
after you stop working on Atlas. Should a search for deployment always bring
back the name of the server Atlas used?

![The agent saves linked notes in a local SQLite file. Notes and links age independently. The agent previews matches and loads selected notes. Loading linked notes together strengthens their connection.](Aether-Memory-Fabric-Design.png)

## Try it in a few seconds

From the source root, run this command with Python 3.10 or later.

```console
python docs/memory-fabric/demo.py --check
```

The [script](demo.py) creates two fictional notes in memory and links them.
It uses a fixed clock, with January 1 as day 1 and January 30 as day 30.
It prints the results and exits successfully if they match the [saved JSON](demo-results.json).
No installation, account, model, network access or personal data is needed.

## What comes back

The lesson says “Before a deployment, test the rollback plan.” The server note
says “Project Atlas runs on Server 7.” The table shows the preview order.

| Clock and link setting | Search for `deployment` | Search for `atlas` | Link strength |
|---|---|---|---:|
| Day 1, either setting | Lesson, server | Server, lesson | 0.80000 |
| Day 30, faster fading after 7 days | Lesson | Server | 0.10000 |
| Day 30, faster fading after 90 days | Lesson, server | Server, lesson | 0.59774 |

The control changes only when the link starts fading faster. Both notes have
the same strength across runs on day 30. With the weaker link, each tag still
finds its own note, and the script checks that both original texts survive.

A separate fresh example checks reinforcement. Previewing the two notes leaves
the link at 0.80. Loading them together raises it to 0.85.

This example illustrates behavior already available in v0.2.0. The [reliability
fixes](../../MEMORY_RELIABILITY.md) cover cases such as several paths to the same
note and preserving a backup when another writer gets there first. The demo
measures engine retrieval. It does not test an agent’s answers or compare memory systems.
