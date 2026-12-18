# Brand Memory: private long-term memory for your brand

**Tell it your brand facts once (colours, fonts, voice, product names) and ask it anything later. Backed by a knowledge graph (Cognee), private to your address.**

## Input
- `brand: <fact>` to save a fact, e.g. `brand: our main colour is forest green #1f5130`
- A question, e.g. `what tone of voice do we use?`
- `list` to see everything it knows, `forget <id>` to delete a fact

## Output
- A confirmation with the fact's id, or the most relevant saved facts, numbered.

## Example prompts
1. `brand: our headline font is Fraunces, body text is Inter`
2. `what colours should a new landing page use?`
3. `list`

## Limits
- Each sender has a separate memory; nobody else can read yours.
- Answers quote your saved facts; it does not invent new ones.

Built by Ayeman Fouad (AI in the Loop).
