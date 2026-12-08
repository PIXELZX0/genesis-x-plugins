---
name: data-analysis
description: Analyse tabular data (CSV, TSV, JSON lines, Excel) on the VM with Python - profile the columns, clean the data, compute statistics, make charts and report the findings. Use when the user gives you a data file or a URL to one and asks a question about it, or asks for a summary, trend, comparison or chart.
---

# Data analysis

## 1. Profile first

Before answering anything, profile the file with the bundled script. It needs only the Python standard library:

```bash
python3 ${CLAUDE_SKILL_DIR}/scripts/profile_csv.py data.csv
```

It prints the row count and, for each column, its inferred type, missing values, distinct values, and the range or most common values. Use `--delimiter ';'` for other separators. For Excel or JSON, convert to CSV first (see below).

Read the profile and note: columns with missing values, columns that look numeric but are stored as text (`"1,234"`, `"$5"`), dates in several formats, and duplicates.

## 2. Set up pandas when needed

For anything beyond the profile, use pandas in a virtual environment:

```bash
python3 -m venv ~/.venv-data && ~/.venv-data/bin/pip install -q pandas matplotlib openpyxl
~/.venv-data/bin/python analysis.py
```

Write the analysis as a script file and run it, so it can be rerun and changed. Excel: `pd.read_excel(path)`; JSON lines: `pd.read_json(path, lines=True)`.

## 3. Analyse

- Clean explicitly and say what you changed: dropped rows, parsed types, filled values.
- Answer the user's question first, then anything surprising you found.
- Check results with a second method when they matter (a total computed two ways, a sample of rows read by eye).
- Charts: save PNGs with matplotlib (`plt.savefig('chart.png', dpi=150, bbox_inches='tight')`), one message per chart, axes labelled with units.

## 4. Report

- The answer, with the numbers that support it.
- A short table of the key figures (Markdown).
- What the data cannot tell you, and the cleaning steps that affect the result.
- Where the script and outputs are on the VM.
