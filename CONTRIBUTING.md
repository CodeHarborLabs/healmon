# Contributing to healmon

Thanks for your interest in contributing!

## How to Contribute

1. **Fork** this repository
2. **Clone** your fork locally
3. **Create a branch** from `main`:
   ```bash
   git checkout -b feat/your-feature
   ```
4. **Make your changes** and test them
5. **Commit** with a clear message
6. **Push** to your fork
7. **Open a Pull Request** against `main`

## Branch Naming

| Prefix | Use for |
|--------|---------|
| `feat/` | New features |
| `fix/` | Bug fixes |
| `docs/` | Documentation changes |
| `refactor/` | Code refactoring |

## Pull Request Guidelines

- Keep PRs focused on a single change
- Include a clear description of what and why
- Test your changes before submitting
- Update the README if needed

## Reporting Issues

- Use GitHub Issues
- Include steps to reproduce for bugs
- Include your OS and Python version

## Development Setup

```bash
git clone https://github.com/YOUR_USERNAME/healmon.git
cd healmon
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
./venv/bin/python3 heal_bot.py config.test.yaml
```

## License

By contributing, you agree that your contributions will be licensed under the MIT License.
