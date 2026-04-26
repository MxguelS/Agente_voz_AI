
from elevenlabs.conversational_ai.conversation import ClientTools
from langchain_community.tools import DuckDuckGoSearchRun

#Funcion para que el asistente busque info de internet
def searchWeb(parameters):
    query = parameters.get("query")
    results = DuckDuckGoSearchRun(query=query)
    return results

#Funcion para que el Asisente pueda crear y guardar la informacion en un txt
def save_to_txt(parameters):
    filename = parameters.get("filename")
    data = parameters.get("data")

    formatted_data = f"{data}"

    with open(filename,"a",encoding="utf-8") as file:
        file.write(formatted_data + "\n")

#Funcion para  que el Asistete pueda crear un archivo html (website)
def create_html_file(parameters):
    filename = parameters.get("filename")
    data = parameters.get("data")
    title = parameters.get("title")

    formatted_html = f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>{title}</title>
    </head>
    <body>
    <h1>{title}</h1>
    <p>{data}</p>
        </div>
    </body>
    </html>
    """

    with open(filename,"w",encoding="utf-8") as file:
        file.write(formatted_html)



# Inicializa el gestor de herramientas del asistente
client_tools = ClientTools()
# Registra las funciones como herramientas disponibles
client_tools.register("searchweb",searchWeb )
client_tools.register("save_to_txt",save_to_txt)
client_tools.register("createHtmlFile",create_html_file)
