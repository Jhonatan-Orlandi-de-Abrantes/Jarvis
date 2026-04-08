import json, os, subprocess, threading, time, numpy as np, sounddevice as sd, speech_recognition as sr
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


def calibrate_claps():
    print("\n=== CALIBRAÇÃO DE PALMAS ===")
    print("Você vai dar 5 palmas para calibrar o threshold.")
    print("Pressione Enter e depois dê as palmas...")
    input()
    
    volumes = []
    try:
        with sd.InputStream(channels=1, samplerate=RATE, dtype="int16", blocksize=CHUNK) as stream:
            print("Gravando... dê as palmas agora!")
            for i in range(15):
                data, _ = stream.read(CHUNK)
                audio_data = np.squeeze(data)
                if audio_data.size > 0:
                    volume = np.sqrt(np.mean(audio_data.astype(np.float32) ** 2))
                    volumes.append(volume)
                    print(f"  [{i+1}/15] Volume: {int(volume)}")
                time.sleep(0.1)
    except Exception as e:
        print(f"Erro na calibração: {e}")
        return
    
    if volumes:
        avg_volume = np.mean(volumes)
        threshold = int(avg_volume * 0.8)
        print(f"\n✓ Threshold sugerido: {threshold}")
        custom = input("Digite o novo threshold (ou pressione Enter para aceitar): ").strip()
        if custom:
            try:
                threshold = int(custom)
            except ValueError:
                pass
        
        config = load_config()
        config["clap_threshold"] = threshold
        save_config(config)
        print(f"✓ Threshold atualizado para: {threshold}\n")


def has_clap_characteristics(audio_data):
    """Detecta características de palma - versão simplificada"""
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


def detect_clap(config, stop_event):
    """Detecta duas palmas consecutivas"""
    try:
        with sd.InputStream(channels=1, samplerate=RATE, dtype="int16", blocksize=CHUNK) as stream:
            clap_count = 0
            last_clap_time = 0.0
            threshold = config["clap_threshold"]

            while not stop_event.is_set():
                data, _ = stream.read(CHUNK)
                audio_data = np.squeeze(data)
                
                if audio_data.size == 0:
                    continue

                volume = np.sqrt(np.mean(audio_data.astype(np.float32) ** 2))
                is_clap_like = has_clap_characteristics(audio_data)

                if volume >= threshold and is_clap_like:
                    now = time.time()
                    if now - last_clap_time >= MIN_CLAP_INTERVAL:
                        clap_count += 1
                        last_clap_time = now
                        print(f"  ✓ Palma {clap_count} detectada")

                        if clap_count >= 2:
                            print("✓ ATIVADO POR PALMAS!")
                            return True

                if clap_count > 0 and time.time() - last_clap_time > MAX_CLAP_INTERVAL:
                    clap_count = 0
    except Exception as error:
        if not stop_event.is_set():
            print(f"Erro ao detectar palmas: {error}")
    
    return False


def play_greeting(config):
    """Toca o arquivo de áudio de saudação em thread separada (não-bloqueante)"""
    greeting_file = config.get("greeting_audio", "greeting.wav")
    if not os.path.exists(greeting_file):
        return
    
    def _play_audio():
        try:
            if librosa is not None:
                data, sr_audio = librosa.load(greeting_file, sr=None, mono=True)
                data = (data * 32767).astype(np.int16)
            else:
                from scipy.io import wavfile
                sr_audio, data = wavfile.read(greeting_file)
                if data.dtype != np.int16:
                    data = (data / np.max(np.abs(data)) * 32767).astype(np.int16)
            
            sd.play(data, sr_audio)
            sd.wait()
            print("  ✓ Saudação tocada")
        except Exception as e:
            print(f"  ⚠ Saudação não disponível: {e}")
    
    audio_thread = threading.Thread(target=_play_audio, daemon=True)
    audio_thread.start()


def detect_voice(stop_event: threading.Event, config):
    """Detecta comando de voz silenciosamente"""
    recognizer = sr.Recognizer()

    while not stop_event.is_set():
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
                voice_command = config.get("voice_command", "jarvis bora")
                
                if voice_command in text:
                    print(f"✓ ATIVADO POR VOZ: '{text}'")
                    open_apps(config)
            except sr.UnknownValueError:
                continue
            except sr.RequestError:
                if not stop_event.is_set():
                    time.sleep(2)
            
        except Exception:
            if not stop_event.is_set():
                time.sleep(1)


def open_apps(config):
    """Abre aplicações configuradas"""
    print("\n► Abrindo aplicações...")
    
    greeting_file = config.get("greeting_audio")
    if greeting_file and os.path.exists(greeting_file):
        play_greeting(config)
    
    apps = config.get("apps", DEFAULT_CONFIG["apps"])
    for app in apps:
        try:
            cmd = app.get("command", "")
            if cmd:
                subprocess.Popen(cmd, shell=True)
                print(f"  ✓ {app.get('name', 'App')} aberto")
        except Exception as error:
            print(f"  ✗ Erro: {error}")
    
    time.sleep(1)


def configure_apps():
    """Menu para configurar apps"""
    print("\n=== CONFIGURAR APPS ===")
    config = load_config()
    apps = config.get("apps", [])
    
    while True:
        print(f"\nApps ({len(apps)}):")
        for i, app in enumerate(apps, 1):
            cmd = str(app.get("command", ""))[:40]
            print(f"  {i}. {app.get('name', 'App')}")
            print(f"     → {cmd}")
        
        print("\n1. Adicionar")
        print("2. Remover")
        print("3. Voltar")
        
        choice = input("\nEscolha: ").strip()
        
        if choice == "1":
            name = input("Nome: ").strip()
            cmd = input("Comando (ex: 'code' ou 'start https://...'): ").strip()
            if name and cmd:
                apps.append({"name": name, "command": cmd})
                config["apps"] = apps
                save_config(config)
                print("✓ Adicionado")
        
        elif choice == "2":
            if not apps:
                print("Vazio!")
                continue
            
            try:
                idx = int(input(f"Remover (1-{len(apps)}): ")) - 1
                if 0 <= idx < len(apps):
                    apps.pop(idx)
                    config["apps"] = apps
                    save_config(config)
                    print("✓ Removido")
            except:
                print("Inválido!")
        
        elif choice == "3":
            break


def configure_greeting():
    print("\n=== CONFIGURAR SAUDAÇÃO ===")
    config = load_config()
    current = config.get("greeting_audio", "greeting.wav")
    
    print(f"Arquivo atual: {current}")
    print("Coloque um arquivo .wav na pasta do Jarvis")
    new_file = input("Digite o novo nome (ou Enter para manter): ").strip()
    
    if new_file:
        config["greeting_audio"] = new_file
        save_config(config)
        print("✓ Saudação atualizada")


def configure_voice_command():
    """Configura a frase de ativação por voz"""
    print("\n=== CONFIGURAR FRASE DE VOZ ===")
    config = load_config()
    current = config.get("voice_command", "jarvis bora")
    
    print(f"Frase atual: '{current}'")
    print("Exemplos: 'jarvis bora', 'olá jarvis', 'ei assistente'")
    new_cmd = input("Digite novo (Enter = manter): ").strip()
    
    if new_cmd:
        config["voice_command"] = new_cmd
        save_config(config)
        print(f"✓ Frase atualizada para: '{new_cmd}'")


def main_menu():
    """Menu principal"""
    while True:
        print("\n╔════════════════════════════╗")
        print("║      JARVIS MENU           ║")
        print("╚════════════════════════════╝")
        print("1. Iniciar Jarvis")
        print("2. Calibrar palmas")
        print("3. Configurar apps")
        print("4. Configurar saudação")
        print("5. Configurar frase de voz")
        print("6. Sair")
        
        choice = input("\nEscolha: ").strip()
        
        if choice == "1":
            start_jarvis()
        elif choice == "2":
            calibrate_claps()
        elif choice == "3":
            configure_apps()
        elif choice == "4":
            configure_greeting()
        elif choice == "5":
            configure_voice_command()
        elif choice == "6":
            print("Saindo...")
            break


def start_jarvis():
    """Inicia Jarvis"""
    config = load_config()
    voice_cmd = config.get("voice_command", "jarvis bora")
    
    print("\n╔════════════════════════════╗")
    print("║    JARVIS INICIADO         ║")
    print("╚════════════════════════════╝")
    print(f"→ Dê 2 palmas ou diga: '{voice_cmd}'")
    print("→ Pressione Ctrl+C para parar\n")

    stop_event = threading.Event()
    voice_thread = threading.Thread(target=detect_voice, args=(stop_event, config), daemon=True)
    voice_thread.start()

    try:
        while True:
            if detect_clap(config, stop_event):
                open_apps(config)
                time.sleep(2)
    except KeyboardInterrupt:
        print("\n\n✓ Encerrando...")
        stop_event.set()
        voice_thread.join(timeout=1)


if __name__ == "__main__":
    if not os.path.exists(CONFIG_FILE):
        save_config(DEFAULT_CONFIG)
    
    main_menu()
