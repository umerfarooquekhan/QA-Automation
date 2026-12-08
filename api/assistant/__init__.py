"""api/assistant - the in-app assistant (the chat in the bottom-right corner).

It is an agent with tools, not a document search bot: it reads runs, the test plan and execution results
straight from Mongo, and it can only PROPOSE changes. Every change is a card the user applies with a click.
"""
