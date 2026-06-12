# PyQuest

> Master Python through interactive coding challenges — right in your browser.

## What It Is

PyQuest is a browser-based game that teaches Python programming through hands-on coding challenges. No setup, no installs, no dependencies — just open and learn.

## Features

- **3 Difficulty Levels**: Beginner, Intermediate, and Advanced
- **36 Total Challenges**: 12 challenges per level covering core Python concepts
- **Interactive Code Editor**: Write and test Python code directly in the browser
- **Instant Feedback**: Get hints and see results immediately
- **Progress Tracking**: Your progress is saved locally (localStorage)
- **Achievements System**: Unlock badges as you progress
- **Streak Counter**: Stay motivated with your solving streak
- **No Dependencies**: Runs entirely in the browser with zero setup

## How to Play

Simply open `index.html` in any modern web browser:

```bash
# macOS
open index.html

# Linux
xdg-open index.html

# Windows
start index.html

# Or just drag the file into your browser
```

## Topics Covered

### Beginner
Variables, print statements, arithmetic, string concatenation, user input, conditionals (if/else), for loops, while loops, lists, functions, f-strings, list operations

### Intermediate
List comprehensions, dictionaries, try/except error handling, classes, inheritance, lambda functions, map, filter, decorators, dictionary comprehensions, multiple exception handling, string methods

### Advanced
Generators, context managers, async/await, singleton pattern, binary search, stack data structure, recursion (Fibonacci), regular expressions, type hints, decorators with arguments, generator expressions, custom iterators

## Scoring

| Action | Points |
|--------|--------|
| Correct answer | +10 |
| Streak bonus | +2 per streak level |
| No hints bonus | +5 |

## Achievements

| Badge | Requirement |
|-------|-------------|
| First Step | Complete your first challenge |
| Unstoppable | Get a 5 challenge streak |
| Python Beginner | Complete all beginner challenges |
| Python Developer | Complete all intermediate challenges |
| Python Master | Complete all advanced challenges |
| Self Reliant | Complete 5 challenges without hints |
| Century | Reach a score of 100 |
| High Scorer | Reach a score of 500 |
| Completionist | Complete all 36 challenges |

## Tech

- Pure HTML/CSS/JavaScript (single file)
- No build step, no frameworks, no server
- Dark theme with smooth animations
- Responsive design (works on mobile)
- Progress saved to localStorage

## License

MIT
