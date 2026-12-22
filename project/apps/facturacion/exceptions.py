"""Excepciones de negocio del dominio facturación, usadas por facturacion/services.py."""


class FacturacionError(Exception):
    """Base de errores de negocio de facturación."""


class SinConfiguracionAfipError(FacturacionError):
    """No hay un punto de venta de ARCA configurado todavía (TaxPayer/PointOfSales, se cargan
    desde /admin/afip/ una vez que el dueño tenga el CUIT, certificado y punto de venta
    habilitados en el sitio de ARCA)."""


class ComprobanteYaEmitidoError(FacturacionError):
    """La venta ya tiene un comprobante fiscal emitido, no se puede volver a facturar."""


class ComprobanteNoEmitidoError(FacturacionError):
    """No hay nada que anular: el comprobante nunca llegó a emitirse (quedó en pendiente o
    error) -una Nota de Crédito sólo tiene sentido contra una Factura con CAE real."""


class ComprobanteYaAnuladoError(FacturacionError):
    """Ya existe una Nota de Crédito validada por ARCA para este comprobante; no se puede
    anular dos veces el mismo comprobante."""


class ClienteSinCuitValidoError(FacturacionError):
    """El cliente es Responsable Inscripto (corresponde Factura A), pero su documento cargado
    no es un CUIT válido de 11 dígitos -ARCA rechaza una Factura A sin el CUIT real del
    receptor, a diferencia de B/C que sí admiten "consumidor final sin identificar"."""
