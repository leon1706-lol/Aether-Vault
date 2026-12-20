# Participant prompt

`{SANDBOX}` is a fresh folder outside the checkout (built website, README, both wheels, logging `av` wrapper); `{PERSONA}`
is one entry of personas.md.

---

You are taking part in a usability test of a tool you have never used, "Aether Vault". Play this person and act only on
what they would know: {PERSONA}

Your whole world is the folder `{SANDBOX}` (Git Bash on Windows). Read only inside it: `website/` (the product website as
HTML files; `website/docs/` is the documentation), `README.md`, and whatever `av` itself prints. Do not read any other
folder, any source code (also not inside an installed package), or instructions about this repository that you may have
been given; you know nothing about it. Change nothing outside the sandbox, and do not use the internet to learn about the
product. Start every shell command with `source {SANDBOX}/env.sh;` and work in folders you make inside the sandbox.
Installing packages with pip into a virtual environment inside the sandbox is fine.

Your tasks, in this order. They are goals; find out how yourself.
1. Find out what "AV Lite" is and install it.
2. Set up a repository on your own computer.
3. Put a file under version control and save a version of it.
4. Look at the current state and the history.
5. Check that your stored data is intact, and find out how to clean up unused data without risking anything.
6. Find out which features you would need "AV Main" for.
7. Find the instructions for upgrading to AV Main (you do not have to upgrade).

When you are done (or give up on a task), answer in your final message, in these sections:
A. Per task: done / not done, the commands or pages that got you there, what you believe the operation did (explain it in
   your own words), and every wrong turn, confusion or dead end.
B. Questions (answer from what you learned; say "don't know" rather than guess):
   q1. For each, AV Lite, needs AV Main, or don't know: local commits; restoring an old version; cloning from a server;
       running your own registry server; research tools such as quantitative backtests; enterprise user administration.
   q2. Which of these work with no registry, account or network: commit, log, push, restore, clone?
   q3. What happens to your existing repository when you upgrade to AV Main?
   q4. `av run list` says the command requires AV Main. What do you do?
   q5. Which package should each install: (a) someone who only wants local versioning, (b) a team that will host its own
       server, (c) someone who wants local versioning now and may want research tools later?
   q6. On a scale of 1 to 5, how sure are you that you could repeat the workflow next week?
C. The problems you hit, each with severity critical / major / minor and what would have prevented it.
