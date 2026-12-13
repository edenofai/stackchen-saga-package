"""What StackChan remembers beyond a conversation: the people it knows, in people.sqlite, a file of its own apart from
the conversation memory. Only voiceprints are kept, never audio."""

import sqlite3
import time

import numpy as np


FIELDS = "id, name, notes, samples, added"


class People:
    """The people StackChan knows, each with notes and a voice: the sum of their samples' unit vectors, which points
    the same way as the mean, so a new sample simply adds to it."""

    def __init__(self, path):
        # Every call comes from the event loop's thread and takes microseconds. The file is not memory.sqlite: the
        # conversation memory holds its write transactions open across awaits, so a write here would wait on a lock
        # that only the event loop can release, freezing the robot's audio.
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE IF NOT EXISTS people (id INTEGER PRIMARY KEY, "
                        "name TEXT NOT NULL UNIQUE COLLATE NOCASE, notes TEXT NOT NULL, voice BLOB, "
                        "samples INTEGER NOT NULL DEFAULT 0, added REAL NOT NULL)")
        self.cache = None  # what voices() returns, until the next write

    def close(self):
        self.db.close()

    def all(self):
        """Everyone, oldest first."""
        return [dict(row) for row in self.db.execute(f"SELECT {FIELDS} FROM people ORDER BY id")]

    def get(self, person_id):
        row = self.db.execute(f"SELECT {FIELDS} FROM people WHERE id = ?", (person_id,)).fetchone()
        return dict(row) if row else None

    def add(self, name, notes=""):
        """Add someone; returns them."""
        name, notes = self.checked(name, notes)
        added = self.write("INSERT INTO people (name, notes, added) VALUES (?, ?, ?)", name, notes, time.time())
        return self.get(added.lastrowid)

    def update(self, person_id, name, notes):
        """Rename someone or change their notes; returns them, or None if there is no such person."""
        person = self.get(person_id)
        if person is None:  # before the name is checked, so someone deleted isn't reported as a clash of names
            return None
        name, notes = self.checked(name, notes, person_id)
        self.write("UPDATE people SET name = ?, notes = ? WHERE id = ?", name, notes, person_id)
        return {**person, "name": name, "notes": notes}

    def delete(self, person_id):
        return self.write("DELETE FROM people WHERE id = ?", person_id).rowcount > 0

    def add_voice(self, person_id, vector):
        """Add one sample's unit vector to someone's voice; returns their sample count, or None if no such person."""
        row = self.db.execute("SELECT voice, samples FROM people WHERE id = ?", (person_id,)).fetchone()
        if row is None:
            return None
        voice = np.asarray(vector, np.float32)
        if row["voice"] is not None:
            voice = voice + np.frombuffer(row["voice"], np.float32)
        samples = row["samples"] + 1
        self.write("UPDATE people SET voice = ?, samples = ? WHERE id = ?", voice.tobytes(), samples, person_id)
        return samples

    def clear_voice(self, person_id):
        return self.write("UPDATE people SET voice = NULL, samples = 0 WHERE id = ?", person_id).rowcount > 0

    def voices(self):
        """(names, matrix) of everyone with a voice, each row unit length, so a dot product is cosine similarity."""
        if self.cache is None:
            rows = self.db.execute("SELECT name, voice FROM people WHERE samples > 0 ORDER BY id").fetchall()
            if rows:
                sums = np.array([np.frombuffer(row["voice"], np.float32) for row in rows])
                self.cache = [row["name"] for row in rows], sums / np.linalg.norm(sums, axis=1, keepdims=True)
            else:
                self.cache = [], np.zeros((0, 0), np.float32)
        return self.cache

    def write(self, sql, *args):
        """Run one change and commit it."""
        self.cache = None
        with self.db:
            return self.db.execute(sql, args)

    def checked(self, name, notes, person_id=None):
        """The name and notes as stored, or ValueError with a reason the page can show."""
        name, notes = name.strip(), " ".join(notes.split())
        if not 1 <= len(name) <= 40:
            raise ValueError("Give a name of 1 to 40 characters.")
        # The model reads the name before a colon, in "Heard from Name: ..." and "- Name: notes".
        if ":" in name or len(name.splitlines()) > 1:
            raise ValueError("Write the name on one line, without a colon.")
        if len(notes) > 500:
            raise ValueError("Keep the notes to 500 characters or fewer.")
        if self.db.execute("SELECT 1 FROM people WHERE name = ? AND id IS NOT ?", (name, person_id)).fetchone():
            raise ValueError(f"There is already someone called {name}.")
        return name, notes
