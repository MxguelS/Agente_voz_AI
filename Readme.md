# Asistente de voz IA con ElevenLabs

Aplicación de chat por voz impulsada por inteligencia artificial, utilizando la API de ElevenLabs.


## Características

- Conversación por voz con un agente de IA  
- Integración con la API de ElevenLabs  
- Procesamiento de entrada y salida de audio  
- Respuestas dinámicas en tiempo real  


## Requisitos

- Python 3.14
- Cuenta en ElevenLabs  
- Variables de entorno `ELEVENLABS_API_KEY` y `AGENT_ID`
- Comandos nativos: `gtk-launch`, `gio`, `wpctl`, `playerctl` y `flatpak` (para aplicaciones Flatpak)

## Instalación

1. Crear una cuenta en:  
   https://elevenlabs.io/

2. Crear un agente  

3. Personalizar el agente y guardar su *Agent ID*  

4. Generar una *API Key*  

5. Activar el entorno virtual de Python:
    - source venv/bin/activate  # Linux/Mac
    - venv\Scripts\activate     # Windows

6. Instalar dependencias:
 ``` bash
 pip install -r requerimientos.txt
```
7. Configurar `ELEVENLABS_API_KEY` y `AGENT_ID` en el entorno antes de ejecutar la aplicación.

8. Iniciar la interfaz:
```bash
./venv/bin/python main.py
```

## Documentación

- Este proyecto está basado en la documentación oficial de ElevenLabs:  
  https://elevenlabs.io/docs/eleven-agents/libraries/python

- El archivo `tools.py` permite agregar tareas o funcionalidades adicionales al agente.  
  Estas herramientas deben configurarse también en la sección de herramientas del agente en ElevenLabs para que puedan ser utilizadas correctamente.

## Herramientas del dashboard de ElevenLabs

El registro local y las definiciones del dashboard deben coincidir exactamente en nombre y parámetros.

| Tool | Required parameters | Optional parameters |
|---|---|---|
| `searchweb` | `query: string` | none |
| `save_to_txt` | `filename: string`, `data: string` | none |
| `createHtmlFile` | `filename: string`, `title: string`, `data: string` | none |
| `openApplication` | `name: string` | none |
| `openPath` | `path: string` | none |
| `findFiles` | `query: string` | none |
| `setVolume` | one of `level: integer`, `change: integer` | none |
| `mediaControl` | `action: reproducir|pausar|alternar|siguiente|anterior` | none |
| `systemStatus` | none | none |
| `closeApplication` | `name: string` | none |
| `creditStatus` | none | none |
