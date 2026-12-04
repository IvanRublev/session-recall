"""The UserPromptSubmit hook's interactive recall: one background search per conversation and its pending result file."""

import json
import re
import threading

from ..core.paths import data_dir, interactive_marker
from ..recall import interactive
from .serving import write_private


class RecallMixin:
    def recall(self, sid, prompt, prompt_id):
        """The UserPromptSubmit hook's request: starts the prompt's interactive search in the background and returns at
        once. A search of the conversation still running is killed and its result dropped."""
        if not re.fullmatch(r"[\w-]+", sid) or interactive_marker().exists():
            return {"ok": False}
        with self.recalling:
            if prompt_id and self.last_prompt.get(sid) == prompt_id:
                return {"ok": True}  # the same prompt again
            self.last_prompt[sid] = prompt_id
            try:
                (data_dir() / "pending" / (sid + ".json")).unlink()  # a result one typed prompt old is dropped
            except FileNotFoundError:
                pass
            if sid in self.searches:
                self.searches[sid].stop()
            mine = self.searches[sid] = interactive.Search(sid, prompt, self.embed_query, self.want)
            (data_dir() / "pending").mkdir(parents=True, exist_ok=True)
            (data_dir() / "pending" / (sid + ".running")).write_text("")
        threading.Thread(target=self.recall_run, args=(mine,), daemon=True).start()
        return {"ok": True}

    def recall_run(self, mine):
        with self.busy():
            self.recall_done(mine, mine.run())

    def recall_done(self, mine, result):
        """Writes `result` as the conversation's pending file and lists its sessions as injected, then removes `.running`;
        a search a newer prompt replaced writes and removes nothing."""
        folder = data_dir() / "pending"
        with self.recalling:
            if self.searches.get(mine.sid) is not mine:
                return
            del self.searches[mine.sid]
            try:
                if result and not interactive_marker().exists():  # switched off while the search ran
                    with open(str(folder / (mine.sid + ".injected")), "a", encoding="utf-8") as handle:
                        handle.write("".join(sid + "\n" for sid in result["sessions"]))
                    write_private(folder / (mine.sid + ".json"), json.dumps(result))
            finally:
                try:
                    (folder / (mine.sid + ".running")).unlink()
                except FileNotFoundError:
                    pass
