import os
import sys
import logging
import argparse
import json
import re
import requests
from bs4 import BeautifulSoup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - [%(levelname)s] - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)

BASE_URL = "https://b2b.datamind.cl"
LOGIN_URL = f"{BASE_URL}/users/sign_in"
BACKEND_DOWNLOADERS_URL = "https://downloaders-backend.datamind.cl/api"

def extract_csrf_token(html_content: str) -> str:
    """Extrae el token CSRF meta tag de la página de inicio de sesión de Rails."""
    soup = BeautifulSoup(html_content, 'html.parser')
    token_tag = soup.find('meta', {'name': 'csrf-token'}) or soup.find('input', {'name': 'authenticity_token'})
    if token_tag:
        return token_tag.get('content') or token_tag.get('value', '')
    return ""

def run_extraction(
    report_slug: str,
    report_title: str,
    week_horizon_label: str,
    week_horizon_value: str,
    week_range: str,
    file_type: str,
    delimiter: str,
    dimensions: str,
    filters_json_str: str,
    target_email: str
):
    """
    Ejecuta el flujo completo de autenticación y solicitud de generación de reporte en Datamind B2B.
    Soporta parametrización dinámica para cualquier informe (Venta Semanal, Inventario, etc.)
    """
    logger.info("=== INICIANDO EXTRACTOR DATAMIND B2B MULTI-REPORTE ===")
    logger.info(f"Report Slug: {report_slug} | Título: {report_title}")
    logger.info(f"Horizonte: {week_horizon_label} ({week_horizon_value}) | Rango Libre: '{week_range}'")
    logger.info(f"Formato: {file_type.upper()} | Delimitador: '{delimiter}' | Correo Destino: {target_email}")

    username = os.getenv("DATAMIND_USER")
    password = os.getenv("DATAMIND_PASSWORD")

    if not username or not password:
        logger.error("❌ Error Crítico: Las variables DATAMIND_USER o DATAMIND_PASSWORD no están configuradas.")
        sys.exit(1)

    parsed_filters = []
    if filters_json_str and filters_json_str.strip():
        try:
            parsed_filters = json.loads(filters_json_str)
            logger.info(f"Filtros dinámicos cargados correctamente ({len(parsed_filters)} reglas).")
        except json.JSONDecodeError as e:
            logger.error(f"❌ Error al parsear JSON de filtros: {str(e)}")
            sys.exit(1)

    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.8"
    })

    try:
        logger.info(f"Paso 1: Accediendo a la página de login: {LOGIN_URL}")
        login_page_res = session.get(LOGIN_URL, timeout=30)
        login_page_res.raise_for_status()

        csrf_token = extract_csrf_token(login_page_res.text)
        if csrf_token:
            logger.info("Token CSRF detectado y guardado.")

        login_payload = {
            "user[email]": username,
            "user[password]": password,
            "authenticity_token": csrf_token
        }

        logger.info("Paso 2: Enviando credenciales de usuario...")
        auth_res = session.post(LOGIN_URL, data=login_payload, timeout=30)

        if auth_res.status_code not in [200, 302]:
            logger.error(f"❌ Fallo de autenticación. Código HTTP: {auth_res.status_code}")
            sys.exit(1)

        logger.info(" Autenticación exitosa en portal Datamind B2B.")

        token_url = f"{BACKEND_DOWNLOADERS_URL}/login?path=/{report_slug.replace('_', '-')}"
        logger.info(f"Paso 3: Solicitando Token JWT de la API: {token_url}")
        
        token_res = session.get(token_url, headers={"Origin": "https://downloaders-frontend.datamind.cl"}, timeout=30)
        jwt_token = ""

        if token_res.status_code == 200:
            token_data = token_res.json()
            jwt_token = token_data.get("token", "")
            if jwt_token:
                logger.info(" Token Bearer JWT obtenido exitosamente.")
                session.headers.update({"Authorization": f"Bearer {jwt_token}"})

        generate_report_url = f"{BACKEND_DOWNLOADERS_URL}/reports/generate/{report_slug}"

        payload = {
            "weekHorizon": {
                "label": week_horizon_label,
                "value": week_horizon_value,
                "isDisabled": False
            },
            "weekRange": week_range,
            "fileType": file_type.lower(),
            "delimiter": delimiter,
            "reportDownloadingTitle": report_title,
            "filters": parsed_filters,
            "dimensions": dimensions
        }

        headers_generate = {
            "Content-Type": "application/json",
            "Origin": "https://downloaders-frontend.datamind.cl",
            "Referer": "https://downloaders-frontend.datamind.cl/"
        }

        logger.info(f"Paso 4: Enviando orden de generación para '{report_title}' ({report_slug})...")
        export_res = session.post(generate_report_url, json=payload, headers=headers_generate, timeout=60)

        if export_res.status_code in [200, 201, 202]:
            response_json = export_res.json() if export_res.text else {}
            logger.info(f" Solicitud aceptada por Datamind. Respuesta del servidor: {response_json}")
            logger.info("El CSV será generado asíncronamente y enviado al correo Outlook configurado.")
        else:
            logger.error(f"❌ Error al solicitar reporte. Código HTTP: {export_res.status_code}")
            logger.error(f"Detalle de error: {export_res.text[:500]}")
            sys.exit(1)

    except requests.exceptions.RequestException as e:
        logger.error(f"❌ Error de red o comunicación HTTP: {str(e)}")
        sys.exit(1)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Extractor Parametrizable Datamind B2B")
    
    parser.add_argument("--report_slug", default="sales_detail_weekly", help="Slug técnico del informe (ej: sales_detail_weekly, stock_detail)")
    parser.add_argument("--report_title", default="Venta-Semanal", help="Título del descargable generado")
    parser.add_argument("--week_horizon_label", default="Últimas 4 semanas", help="Etiqueta del horizonte (ej: Últimas 4 semanas)")
    parser.add_argument("--week_horizon_value", default="867,866,865,864", help="Valores numéricos de semanas separados por coma")
    parser.add_argument("--week_range", default="", help="Semanas en selección libre (dejar vacío si se usa week_horizon)")
    parser.add_argument("--file_type", default="csv", help="Formato de archivo: csv o xlsx")
    parser.add_argument("--delimiter", default=",", help="Delimitador de campos (ej: , o ;)")
    parser.add_argument("--dimensions", default="C_CUSTOMER_DESC,C_CENTER_DESC,C_REGION,C_FORMATO,C_TASK2_U_11,P_ATTRIBUTE_9", help="Campos o dimensiones a exportar separadas por coma")
    parser.add_argument("--filters_json", default="[]", help="JSON string con el array de filtros ([{'field':..., 'fieldName':..., 'values':...}])")
    parser.add_argument("--target_email", required=True, help="Correo de destino corporativo")

    args = parser.parse_args()

    run_extraction(
        report_slug=args.report_slug,
        report_title=args.report_title,
        week_horizon_label=args.week_horizon_label,
        week_horizon_value=args.week_horizon_value,
        week_range=args.week_range,
        file_type=args.file_type,
        delimiter=args.delimiter,
        dimensions=args.dimensions,
        filters_json_str=args.filters_json,
        target_email=args.target_email
    )
