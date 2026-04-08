import json, os, sys, threading, time, copy, subprocess, numpy as np, sounddevice as sd, speech_recognition as sr, tkinter as tk, pystray, winreg
from tkinter import simpledialog, messagebox
from PIL import Image, ImageDraw
from pystray import MenuItem as Item

CHUNK = 2048
RATE = 44100
MIN_CLAP_INTERVAL = 0.2
MAX_CLAP_INTERVAL = 1.5

APP_NAME = "Jarvis"
VOICE_DEFAULT = "jarvis bora"

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(APP_DIR, "jarvis_config.json")


DEFAULT_CONFIG = {
    "clap_threshold": 12000,
    "voice_command": VOICE_DEFAULT,
    "apps": [
        {"name": "VS Code", "command": "code"},
        {"name": "YouTube Music", "command": "start https://music.youtube.com"},
    ],
    "greeting_audio": "greeting.wav",
}


def resource_path(relative_path: str) -> str:
    """Resolve caminho de recurso tanto no script quanto no exe."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base_path = sys._MEIPASS
    else:
        base_path = APP_DIR
    return os.path.join(base_path, relative_path)


def load_config():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return copy.deepcopy(DEFAULT_CONFIG)


def save_config(config):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)


def create_icon():
    """Carrega o ícone .ico para a bandeja e fallback se não encontrar."""
    possible_paths = [
        resource_path("ico.ico"),
        os.path.join(APP_DIR, "ico.ico"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else APP_DIR, "ico.ico"),
    ]

    for path in possible_paths:
        if path and os.path.exists(path):
            try:
                return Image.open(path).convert("RGBA")
            except Exception:
                pass

    size = (64, 64)
    image = Image.new("RGBA", size, (30, 30, 46, 255))
    draw = ImageDraw.Draw(image)
    draw.ellipse((10, 10, 54, 54), fill=(0, 255, 0, 255), outline=(0, 255, 0, 255))
    draw.text((24, 18), "J", fill=(30, 30, 46, 255))
    return image


def get_startup_folder():
    return os.path.join(os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs\Startup")


def get_startup_bat_path():
    return os.path.join(get_startup_folder(), f"{APP_NAME}.bat")


def get_startup_command():
    """
    Monta o comando correto para iniciar o Jarvis.
    - Se for .exe, usa o próprio executável.
    - Se for .py, usa pythonw.exe quando possível para não abrir console.
    """
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'

    script_path = os.path.abspath(sys.argv[0])
    python_exe = sys.executable
    python_dir = os.path.dirname(python_exe)
    pythonw_exe = os.path.join(python_dir, "pythonw.exe")

    interpreter = pythonw_exe if os.path.exists(pythonw_exe) else python_exe
    return f'"{interpreter}" "{script_path}"'


def is_startup_enabled():
    """Verifica se Jarvis está na inicialização do Windows."""
    try:
        registry_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        registry_key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry_path)
        try:
            winreg.QueryValueEx(registry_key, APP_NAME)
            return True
        except FileNotFoundError:
            pass
        finally:
            winreg.CloseKey(registry_key)

        return os.path.exists(get_startup_bat_path())
    except Exception:
        return False


def enable_startup():
    """Adiciona Jarvis à inicialização do Windows de forma mais confiável."""
    try:
        command = get_startup_command()

        registry_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        registry_key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry_path, 0, winreg.KEY_SET_VALUE)
        winreg.SetValueEx(registry_key, APP_NAME, 0, winreg.REG_SZ, command)
        winreg.CloseKey(registry_key)

        startup_dir = get_startup_folder()
        os.makedirs(startup_dir, exist_ok=True)

        bat_path = get_startup_bat_path()
        bat_content = f'@echo off\r\nstart "" {command}\r\nexit /b\r\n'

        with open(bat_path, "w", encoding="utf-8") as f:
            f.write(bat_content)

        return True
    except Exception as e:
        print("Erro startup:", e)
        return False


def disable_startup():
    """Remove Jarvis da inicialização do Windows."""
    try:
        registry_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        registry_key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry_path, 0, winreg.KEY_SET_VALUE)
        try:
            winreg.DeleteValue(registry_key, APP_NAME)
        except FileNotFoundError:
            pass
        finally:
            winreg.CloseKey(registry_key)

        bat_path = get_startup_bat_path()
        if os.path.exists(bat_path):
            os.remove(bat_path)

        return True
    except Exception as e:
        print("Erro ao desativar startup:", e)
        return False

class JarvisGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Jarvis")
        self.root.geometry("400x350")
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)

        self.window_icon_path = None
        for candidate in [resource_path("ico.ico"), os.path.join(APP_DIR, "ico.ico")]:
            if os.path.exists(candidate):
                self.window_icon_path = candidate
                break
        if self.window_icon_path:
            try:
                self.root.iconbitmap(self.window_icon_path)
            except Exception:
                pass

        self.config = load_config()
        self.is_running = False
        self.stop_event = None
        self.clap_thread = None
        self.voice_thread = None
        self.tray_icon = None
        self.tray_thread = None

        self.create_widgets()
        self.root.withdraw()

    def create_widgets(self):
        """Cria interface."""
        self.main_frame = tk.Frame(self.root)
        self.main_frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        self.status_label = tk.Label(
            self.main_frame,
            text="✓ Pronto",
            fg="green",
            font=("Arial", 10, "bold")
        )
        self.status_label.pack(pady=5)

        btn_frame = tk.Frame(self.main_frame)
        btn_frame.pack(pady=10)

        self.start_btn = tk.Button(
            btn_frame,
            text="► Iniciar",
            command=self.start_jarvis,
            bg="green",
            fg="white",
            width=18,
        )
        self.start_btn.pack(pady=4)

        self.stop_btn = tk.Button(
            btn_frame,
            text="■ Parar",
            command=self.stop_jarvis,
            bg="red",
            fg="white",
            width=18,
            state="disabled"
        )
        self.stop_btn.pack(pady=4)

        config_frame = tk.Frame(self.main_frame)
        config_frame.pack(pady=8)

        tk.Button(config_frame, text="Calibrar Palmas", command=self.calibrate, width=22).pack(pady=3)
        tk.Button(config_frame, text="Configurar Apps", command=self.config_apps, width=22).pack(pady=3)
        tk.Button(config_frame, text="Frase de Voz", command=self.config_voice, width=22).pack(pady=3)

        self.startup_btn = tk.Button(
            config_frame,
            text=self.get_startup_text(),
            command=self.toggle_startup,
            width=22
        )
        self.startup_btn.pack(pady=3)

        tk.Button(config_frame, text="Fechar", command=self.hide_window, width=22).pack(pady=3)

    def get_startup_text(self):
        return "☑ Iniciar no Windows" if is_startup_enabled() else "☐ Iniciar no Windows"

    def refresh_startup_button(self):
        if hasattr(self, "startup_btn"):
            self.startup_btn.config(text=self.get_startup_text())

    def log(self, msg):
        """Log na GUI."""
        self.status_label.config(text=msg)
        self.root.update_idletasks()
        self.root.update()

    def start_jarvis(self):
        """Inicia Jarvis."""
        if self.is_running:
            return

        self.is_running = True
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.log("▶ Jarvis rodando...")

        self.config = load_config()
        self.stop_event = threading.Event()

        self.voice_thread = threading.Thread(target=self.voice_loop, daemon=True)
        self.voice_thread.start()

        self.clap_thread = threading.Thread(target=self.clap_loop, daemon=True)
        self.clap_thread.start()

        self.update_tray_menu()

    def stop_jarvis(self):
        """Para Jarvis."""
        if not self.is_running:
            return

        self.is_running = False
        if self.stop_event:
            self.stop_event.set()

        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.log("✓ Parado")

        if self.voice_thread:
            self.voice_thread.join(timeout=1)
        if self.clap_thread:
            self.clap_thread.join(timeout=1)

        self.update_tray_menu()

    def clap_loop(self):
        """Loop de detecção de palmas."""
        while self.is_running and self.stop_event and not self.stop_event.is_set():
            try:
                if self.detect_clap():
                    self.open_apps()
                    time.sleep(2)
            except Exception as e:
                print(f"Erro clap: {e}")
                time.sleep(1)

    def voice_loop(self):
        """Loop de detecção de voz."""
        recognizer = sr.Recognizer()

        while self.is_running and self.stop_event and not self.stop_event.is_set():
            try:
                voice_command = self.config.get("voice_command", VOICE_DEFAULT).lower()

                audio = sd.rec(int(4 * RATE), samplerate=RATE, channels=1, dtype="int16")
                sd.wait()

                audio_data = np.squeeze(audio)
                volume = np.sqrt(np.mean(audio_data.astype(np.float32) ** 2))

                if volume < 300:
                    continue

                raw_data = audio_data.tobytes()
                audio_obj = sr.AudioData(raw_data, RATE, 2)

                try:
                    text = recognizer.recognize_google(audio_obj, language="pt-BR").lower()
                    if voice_command in text:
                        self.log(f"✓ VOZ: '{text}'")
                        self.open_apps()
                except sr.UnknownValueError:
                    continue
                except sr.RequestError:
                    time.sleep(2)

            except Exception:
                time.sleep(1)

    def detect_clap(self):
        """Detecta palmas."""
        try:
            with sd.InputStream(channels=1, samplerate=RATE, dtype="int16", blocksize=CHUNK) as stream:
                clap_count = 0
                last_clap_time = 0.0
                threshold = int(self.config.get("clap_threshold", DEFAULT_CONFIG["clap_threshold"]))

                for _ in range(100):
                    if self.stop_event and self.stop_event.is_set():
                        return False

                    data, _ = stream.read(CHUNK)
                    audio_data = np.squeeze(data)

                    if audio_data.size == 0:
                        continue

                    volume = np.sqrt(np.mean(audio_data.astype(np.float32) ** 2))
                    is_clap = self.has_clap_characteristics(audio_data)

                    if volume >= threshold and is_clap:
                        now = time.time()
                        if now - last_clap_time >= MIN_CLAP_INTERVAL:
                            clap_count += 1
                            last_clap_time = now

                            if clap_count >= 2:
                                self.log("✓ PALMAS")
                                return True

                    if clap_count > 0 and time.time() - last_clap_time > MAX_CLAP_INTERVAL:
                        clap_count = 0
        except Exception as e:
            print(f"Erro: {e}")

        return False

    def has_clap_characteristics(self, audio_data):
        """Detecção de palmas."""
        if audio_data.size < 512:
            return False

        try:
            audio_float = audio_data.astype(np.float32) / 32768.0
            envelope = np.abs(audio_float)
            mean_env = np.mean(envelope)
            max_env = np.max(envelope)

            if mean_env <= 0:
                return False

            dynamic_range = max_env / mean_env
            if dynamic_range < 1.5:
                return False

            zero_crossings = np.sum(np.abs(np.diff(np.sign(audio_float)))) / 2
            zcr = zero_crossings / len(audio_float)

            if zcr < 0.08:
                return False

            return True
        except Exception:
            return False

    def open_apps(self):
        """Abre apps."""
        apps = self.config.get("apps", DEFAULT_CONFIG["apps"])
        for app in apps:
            try:
                cmd = app.get("command", "")
                if cmd:
                    subprocess.Popen(cmd, shell=True)
            except Exception:
                pass

    def calibrate(self):
        """Calibração de palmas."""
        messagebox.showinfo("Calibração", "Pressione OK, depois dê 5 palmas")

        volumes = []
        try:
            with sd.InputStream(channels=1, samplerate=RATE, dtype="int16", blocksize=CHUNK) as stream:
                for _ in range(15):
                    data, _ = stream.read(CHUNK)
                    audio_data = np.squeeze(data)
                    if audio_data.size > 0:
                        volume = np.sqrt(np.mean(audio_data.astype(np.float32) ** 2))
                        volumes.append(volume)
                    time.sleep(0.1)
        except Exception as e:
            messagebox.showerror("Erro", str(e))
            return

        if volumes:
            avg_volume = np.mean(volumes)
            threshold = int(avg_volume * 0.8)

            new_val = simpledialog.askinteger("Threshold", f"Sugerido: {threshold}", initialvalue=threshold)
            if new_val:
                self.config["clap_threshold"] = int(new_val)
                save_config(self.config)
                messagebox.showinfo("✓", f"Salvo: {new_val}")

    def config_apps(self):
        """Configurar apps."""
        win = tk.Toplevel(self.root)
        win.title("Configurar Apps")
        win.geometry("420x360")

        container = tk.Frame(win)
        container.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        title = tk.Label(container, text="", font=("Arial", 10, "bold"))
        title.pack(anchor="w")

        list_frame = tk.Frame(container)
        list_frame.pack(fill=tk.BOTH, expand=True, pady=8)

        def render():
            for widget in list_frame.winfo_children():
                widget.destroy()

            apps = self.config.get("apps", [])
            title.config(text=f"Apps ({len(apps)})")

            if not apps:
                tk.Label(list_frame, text="Nenhum app configurado.").pack(anchor="w")
                return

            for i, app in enumerate(apps):
                row = tk.Frame(list_frame)
                row.pack(fill=tk.X, pady=4)

                label_text = f"{app.get('name', 'Sem nome')} → {app.get('command', '')}"
                tk.Label(row, text=label_text, anchor="w", justify="left", wraplength=300).pack(side=tk.LEFT, fill=tk.X, expand=True)

                tk.Button(
                    row,
                    text="Remover",
                    fg="red",
                    command=lambda idx=i: self.remove_app(idx, render)
                ).pack(side=tk.RIGHT, padx=4)

        btn_row = tk.Frame(container)
        btn_row.pack(fill=tk.X, pady=5)

        tk.Button(btn_row, text="Adicionar", command=lambda: self.add_app(render)).pack(side=tk.LEFT)
        tk.Button(btn_row, text="Fechar", command=win.destroy).pack(side=tk.RIGHT)

        render()

    def add_app(self, refresh_callback=None):
        """Adiciona app."""
        name = simpledialog.askstring("Nome", "Nome do app:")
        if not name:
            return

        cmd = simpledialog.askstring("Comando", "Comando (ex: code, start https://...)")
        if not cmd:
            return

        apps = self.config.get("apps", [])
        apps.append({"name": name, "command": cmd})
        self.config["apps"] = apps
        save_config(self.config)
        messagebox.showinfo("✓", "App adicionado!")

        if callable(refresh_callback):
            refresh_callback()

    def remove_app(self, index, refresh_callback=None):
        """Remove app da lista."""
        apps = self.config.get("apps", [])

        if 0 <= index < len(apps):
            removed = apps.pop(index)
            self.config["apps"] = apps
            save_config(self.config)
            messagebox.showinfo("✓", f"Removido: {removed.get('name', 'App')}")
            if callable(refresh_callback):
                refresh_callback()

    def config_voice(self):
        """Configura frase de voz."""
        current = self.config.get("voice_command", VOICE_DEFAULT)
        new_cmd = simpledialog.askstring("Frase de Voz", f"Atual: '{current}'", initialvalue=current)

        if new_cmd and new_cmd != current:
            self.config["voice_command"] = new_cmd
            save_config(self.config)
            messagebox.showinfo("✓", f"Novo comando salvo: '{new_cmd}'")
    
    def setup_tray(self):
        """Configura ícone e menu da bandeja do sistema."""
        def on_show(icon, item):
            self.show_window()

        def on_quit(icon, item):
            try:
                self.stop_jarvis()
            except Exception:
                pass
            try:
                if self.tray_icon:
                    self.tray_icon.stop()
            except Exception:
                pass
            self.root.after(0, self.root.destroy)

        def on_toggle_run(icon, item):
            if self.is_running:
                self.stop_jarvis()
            else:
                self.start_jarvis()

        def on_startup(icon, item):
            self.toggle_startup()
            self.update_tray_menu()

        tray_image = create_icon()

        self.tray_icon = pystray.Icon(
            APP_NAME,
            tray_image,
            menu=pystray.Menu(
                Item(lambda item: "■ Parar" if self.is_running else "► Iniciar", on_toggle_run),
                Item(lambda item: self.get_startup_text(), on_startup),
                Item("🔧 Interface", on_show),
                Item("❌ Sair", on_quit),
            ),
        )

        self.tray_thread = threading.Thread(target=self.tray_icon.run, daemon=True)
        self.tray_thread.start()

    def update_tray_menu(self):
        """Atualiza texto do menu da bandeja quando o estado muda."""
        try:
            if self.tray_icon:
                self.tray_icon.update_menu()
        except Exception:
            pass

    def show_window(self):
        """Mostra a janela do aplicativo."""
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def hide_window(self):
        """Esconde a janela para a bandeja do sistema."""
        self.root.withdraw()

    def toggle_startup(self):
        """Ativa/desativa inicialização do Windows."""
        if is_startup_enabled():
            if disable_startup():
                messagebox.showinfo("✓", "Inicialização desativada")
            else:
                messagebox.showerror("Erro", "Não foi possível desativar a inicialização.")
        else:
            if enable_startup():
                messagebox.showinfo("✓", "Jarvis iniciará com o Windows")
            else:
                messagebox.showerror("Erro", "Não foi possível ativar a inicialização.")

        self.refresh_startup_button()


if __name__ == "__main__":
    if not os.path.exists(CONFIG_FILE):
        save_config(DEFAULT_CONFIG)

    root = tk.Tk()
    app = JarvisGUI(root)
    app.setup_tray()

    root.after(500, app.start_jarvis)

    root.mainloop()