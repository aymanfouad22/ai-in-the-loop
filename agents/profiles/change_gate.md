# Change Gate: did something meaningful change between two images?

**Send two images (or one now and one later) and get a yes/no, how much changed, and where, using a fast pixel comparison with no AI model.**

## Input
- Two images in one message (before, after), or one image per message (each compared with your previous one).
- Optional: `low`, `medium` or `high` for how much change counts (0.5%, 1.5%, 4% of the picture).

## Output
- Whether it changed, the percentage of the picture, and the region (top/middle/bottom, left/centre/right, pixel box).

## Example prompts
1. *(two photos of a whiteboard)* "did anything change? high"
2. *(screenshot)* then later *(another screenshot)* "low"
3. *(two product photos)* "what changed between these?"

## Limits
- Compares pixels: it says where something changed, not what it is.
- Up to 10 MB per image; 30 comparisons per 10 minutes per user.

Built by Ayeman Fouad (AI in the Loop).
