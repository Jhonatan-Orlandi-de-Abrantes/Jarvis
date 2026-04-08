import json, subprocess, threading, time, numpy as np, sounddevice as sd, speech_recognition as sr, tkinter as tk, pystray, winreg, os, sys
from tkinter import simpledialog, messagebox
from PIL import Image, ImageDraw
from pystray import MenuItem as Item

try:
    import librosa
except ImportError:
    librosa = None


CHUNK = 2048
RATE = 44100
MIN_CLAP_INTERVAL = 0.2
MAX_CLAP_INTERVAL = 1.5
CONFIG_FILE = "jarvis_config.json"

DEFAULT_CONFIG = {
    "clap_threshold": 12000,
    "voice_command": "jarvis bora",
    "apps": [
        {"name": "VS Code", "command": "code"},
        {"name": "YouTube Music", "command": "start https://music.youtube.com"},
    ],
    "greeting_audio": "greeting.wav"
}


def load_config():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r") as f:
            return json.load(f)
    return DEFAULT_CONFIG.copy()


def save_config(config):
    with open(CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2)


def create_icon():
    """Carrega ícone do arquivo ico.ico para a bandeja"""
    # Encontrar o caminho do ico.ico
    icon_path = None
    
    # Se for executável PyInstaller
    if getattr(sys, 'frozen', False):
        # Procurar no diretório do executável
        base_dir = sys._MEIPASS if hasattr(sys, '_MEIPASS') else os.path.dirname(sys.executable)
        icon_path = os.path.join(base_dir, 'ico.ico')
        if not os.path.exists(icon_path):
            icon_path = os.path.join(os.path.dirname(sys.executable), 'ico.ico')
    else:
        # Se for script Python, procurar no diretório do script
        script_dir = os.path.dirname(os.path.abspath(__file__))
        icon_path = os.path.join(script_dir, '..', 'ico.ico')  # Subir um nível
        if not os.path.exists(icon_path):
            icon_path = os.path.join(script_dir, 'ico.ico')
    
    # Tentar carregar o ícone
    if icon_path and os.path.exists(icon_path):
        try:
            return Image.open(icon_path).convert('RGBA')
        except:
            pass
    
    # Fallback: criar ícone verde se não encontrar ico.ico
    size = (64, 64)
    image = Image.new('RGB', size, color='#1e1e2e')
    draw = ImageDraw.Draw(image)
    draw.ellipse([10, 10, 54, 54], fill='#00ff00', outline='#00ff00')
    draw.text((22, 18), 'J', fill='#1e1e2e', font=None)
    return image


def is_startup_enabled():
    """Verifica se Jarvis está na inicialização do Windows"""
    try:
        registry_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        registry_key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry_path)
        try:
            winreg.QueryValueEx(registry_key, "Jarvis")
            return True
        except FileNotFoundError:
            return False
        finally:
            winreg.CloseKey(registry_key)
    except:
        return False


def enable_startup():
    """Adiciona Jarvis à inicialização do Windows"""
    try:
        # Obter caminho do executável
        if getattr(sys, 'frozen', False):
            executable_path = sys.executable
        else:
            executable_path = os.path.abspath(sys.argv[0])
        
        registry_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        registry_key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry_path, 0, winreg.KEY_SET_VALUE)
        winreg.SetValueEx(registry_key, "Jarvis", 0, winreg.REG_SZ, executable_path)
        winreg.CloseKey(registry_key)
        return True
    except:
        return False


def disable_startup():
    """Remove Jarvis da inicialização do Windows"""
    try:
        registry_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        registry_key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry_path, 0, winreg.KEY_SET_VALUE)
        winreg.DeleteValue(registry_key, "Jarvis")
        winreg.CloseKey(registry_key)
        return True
    except:
        return False


class JarvisGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Jarvis - Voice Assistant")
        self.root.geometry("400x400")
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)
        self.config = load_config()
        self.is_running = False
        self.stop_event = None
        self.clap_thread = None
        self.voice_thread = None
        self.tray_icon = None
        
        self.create_widgets()
        self.root.withdraw()  # Esconde a janela no início
        
    def create_widgets(self):
        """Cria interface"""
        # Status
        self.status_label = tk.Label(self.root, text="✓ Pronto", fg="green", font=("Arial", 10, "bold"))
        self.status_label.pack(pady=5)
        
        # Botões
        btn_frame = tk.Frame(self.root)
        btn_frame.pack(pady=10)
        
        self.start_btn = tk.Button(btn_frame, text="► Iniciar", command=self.start_jarvis, bg="green", fg="white", width=15)
        self.start_btn.pack(pady=5)
        
        self.stop_btn = tk.Button(btn_frame, text="■ Parar", command=self.stop_jarvis, bg="red", fg="white", width=15, state="disabled")
        self.stop_btn.pack(pady=5)
        
        # Config
        config_frame = tk.Frame(self.root)
        config_frame.pack(pady=5)
        
        tk.Button(config_frame, text="Calibrar Palmas", command=self.calibrate, width=20).pack(pady=2)
        tk.Button(config_frame, text="Configurar Apps", command=self.config_apps, width=20).pack(pady=2)
        tk.Button(config_frame, text="Frase de Voz", command=self.config_voice, width=20).pack(pady=2)
        
        # Startup
        startup_status = "☑ Iniciar no Windows" if is_startup_enabled() else "☐ Iniciar no Windows"
        tk.Button(config_frame, text=startup_status, command=self.toggle_startup, width=20).pack(pady=2)
        
        tk.Button(config_frame, text="Fechar", command=self.hide_window, width=20).pack(pady=2)
        
    def log(self, msg):
        """Log na GUI"""
        self.status_label.config(text=msg)
        self.root.update()
        
    def start_jarvis(self):
        """Inicia Jarvis"""
        if self.is_running:
            return
        
        self.is_running = True
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.log("▶ Jarvis rodando...")
        
        self.config = load_config()
        self.stop_event = threading.Event()
        
        # Threads
        self.voice_thread = threading.Thread(target=self.voice_loop, daemon=True)
        self.voice_thread.start()
        
        self.clap_thread = threading.Thread(target=self.clap_loop, daemon=True)
        self.clap_thread.start()
        
    def stop_jarvis(self):
        """Para Jarvis"""
        if not self.is_running:
            return
        
        self.is_running = False
        self.stop_event.set()
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.log("✓ Parado")
        
        if self.voice_thread:
            self.voice_thread.join(timeout=1)
        if self.clap_thread:
            self.clap_thread.join(timeout=1)
            
    def clap_loop(self):
        """Loop de detecção de palmas"""
        while self.is_running and not self.stop_event.is_set():
            try:
                if self.detect_clap():
                    self.open_apps()
                    time.sleep(2)
            except Exception as e:
                print(f"Erro clap: {e}")
                time.sleep(1)
    
    def voice_loop(self):
        """Loop de detecção de voz"""
        recognizer = sr.Recognizer()
        voice_command = self.config.get("voice_command", "jarvis bora")
        
        while self.is_running and not self.stop_event.is_set():
            try:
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
            except:
                time.sleep(1)
    
    def detect_clap(self):
        """Detecta palmas"""
        try:
            with sd.InputStream(channels=1, samplerate=RATE, dtype="int16", blocksize=CHUNK) as stream:
                clap_count = 0
                last_clap_time = 0.0
                threshold = self.config["clap_threshold"]
                
                for _ in range(100):  # Timeout ~1s
                    if self.stop_event.is_set():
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
        """Detecção de palmas"""
        if audio_data.size < 512:
            return False
        
        try:
            audio_float = audio_data.astype(np.float32) / 32768.0
            envelope = np.abs(audio_float)
            mean_env = np.mean(envelope)
            max_env = np.max(envelope)
            
            if mean_env > 0:
                dynamic_range = max_env / mean_env
            else:
                return False
            
            if dynamic_range < 1.5:
                return False
            
            zero_crossings = np.sum(np.abs(np.diff(np.sign(audio_float)))) / 2
            zcr = zero_crossings / len(audio_float)
            
            if zcr < 0.08:
                return False
            
            return True
        except:
            return False
    
    def open_apps(self):
        """Abre apps"""
        apps = self.config.get("apps", DEFAULT_CONFIG["apps"])
        for app in apps:
            try:
                cmd = app.get("command", "")
                if cmd:
                    subprocess.Popen(cmd, shell=True)
            except:
                pass
    
    def calibrate(self):
        """Calibração de palmas"""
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
                self.config["clap_threshold"] = new_val
                save_config(self.config)
                messagebox.showinfo("✓", f"Salvo: {new_val}")
    
    def config_apps(self):
        """Configurar apps"""
        # Janela separada
        win = tk.Toplevel(self.root)
        win.title("Configurar Apps")
        win.geometry("400x300")
        
        apps = self.config.get("apps", [])
        
        tk.Label(win, text=f"Apps ({len(apps)})").pack()
        
        frame = tk.Frame(win)
        frame.pack(fill=tk.BOTH, expand=True)
        
        for i, app in enumerate(apps):
            tk.Label(frame, text=f"{i+1}. {app['name']} → {app['command'][:30]}").pack()
        
        tk.Button(win, text="Adicionar", command=lambda: self.add_app(win)).pack(pady=5)
    
    def add_app(self, win):
        """Adiciona app"""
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
    
    def config_voice(self):
        """Configura frase de voz"""
        current = self.config.get("voice_command", "jarvis bora")
        new_cmd = simpledialog.askstring("Frase de Voz", f"Atual: '{current}'", initialvalue=current)
        
        if new_cmd and new_cmd != current:
            self.config["voice_command"] = new_cmd
            save_config(self.config)
            messagebox.showinfo("✓", f"Novo comando: '{new_cmd}'")
    
    def setup_tray(self):
        """Configura ícone e menu da bandeja do sistema"""
        def on_show(icon, item):
            self.show_window()
        
        def on_quit(icon, item):
            self.stop_jarvis()
            self.tray_icon.stop()
            self.root.destroy()
        
        def on_start(icon, item):
            if not self.is_running:
                self.start_jarvis()
        
        def on_stop(icon, item):
            if self.is_running:
                self.stop_jarvis()
        
        def on_startup(icon, item):
            self.toggle_startup()
        
        startup_text = "☑ Iniciar com Windows" if is_startup_enabled() else "☐ Iniciar com Windows"
        
        menu = (
            Item('► Iniciar', on_start),
            Item('■ Parar', on_stop),
            Item(startup_text, on_startup),
            Item('🔧 Interface', on_show),
            Item('❌ Sair', on_quit),
        )
        
        icon = create_icon()
        self.tray_icon = pystray.Icon("Jarvis", icon, menu=menu)
        
        # Rodar bandeja em thread separada
        tray_thread = threading.Thread(target=self.tray_icon.run, daemon=True)
        tray_thread.start()
    
    def show_window(self):
        """Mostra a janela do aplicativo"""
        self.root.deiconify()
        self.root.lift()
        self.root.focus()
    
    def hide_window(self):
        """Esconde a janela para a bandeja do sistema"""
        self.root.withdraw()
    
    def toggle_startup(self):
        """Ativa/desativa inicialização do Windows"""
        if is_startup_enabled():
            disable_startup()
            messagebox.showinfo("✓", "Inicialização desativada")
        else:
            enable_startup()
            messagebox.showinfo("✓", "Jarvis iniciará com o Windows")


if __name__ == "__main__":
    if not os.path.exists(CONFIG_FILE):
        save_config(DEFAULT_CONFIG)
    
    root = tk.Tk()
    app = JarvisGUI(root)
    app.setup_tray()
    
    # Inicializa Jarvis automaticamente
    root.after(500, app.start_jarvis)
    
    root.mainloop()
