"""cipm-cli: Agent-first JSON CLI and reproducible ETL for Spanish CIPM agreements."""

__version__ = "0.1.0"
PARSER_VERSION = "0.1.0"
USER_AGENT = f"cipm-cli/{__version__}"

REGULATORY_NOTICE = (
    "Los acuerdos de la Comisión Interministerial de Precios de los Medicamentos (CIPM) "
    "son propuestas provisionales sujetas a trámite de alegaciones y no constituyen "
    "resolución definitiva hasta la Resolución expresa de la Dirección General de Cartera "
    "Común de Servicios del Sistema Nacional de Salud y Farmacia (DGCYF) y su "
    "incorporación al Nomenclátor oficial de facturación."
)

__all__ = [
    "__version__",
    "PARSER_VERSION",
    "USER_AGENT",
    "REGULATORY_NOTICE",
]
