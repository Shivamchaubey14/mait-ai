"""
Make sure the AI photo check's vision model is in Ollama, downloading it if not.

Run by the live deploy (scripts/deploy/deploy-live.ps1) after each release, in the background.
Blocking: prints progress and exits 0 when the model is ready, 1 when it could not be fetched.
The app also starts the same download by itself when it finds the model missing.
"""

from django.core.management.base import BaseCommand

from apps.ai_events import photo_gate


class Command(BaseCommand):
    help = "Download the AI photo check's vision model into Ollama if it is missing."

    def handle(self, *args, **options):
        if photo_gate.mode() == photo_gate.MODE_OFF:
            self.stdout.write("Photo check is off (PHOTO_GATE_MODE=off); nothing to do.")
            return
        from django.core.cache import cache

        cache.delete(f"photo_gate:status:{photo_gate.base_url()}:{photo_gate.model_name()}")
        state = photo_gate.status(auto_pull=False)
        model = state["model"]
        if not state["online"]:
            self.stderr.write(f"Ollama is not answering at {photo_gate.base_url()}.")
            raise SystemExit(1)
        if state["model_ready"]:
            self.stdout.write(f"{model} is already installed; loading it into memory.")
            photo_gate.load_model()
            return
        self.stdout.write(f"Downloading {model} into Ollama…")

        def progress(text, percent):
            self.stdout.write(f"  {percent:3d}%  {text}")

        if not photo_gate.pull_model(progress=progress):
            self.stderr.write(f"Could not download {model}.")
            raise SystemExit(1)
        self.stdout.write(f"{model} is ready.")
