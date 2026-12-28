from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db import models

# Create your models here.
from caja.constants import MEDIOS_PAGO_GASTO, TIPOS_MOVIMIENTO_CAJA
from cliente.models import Cliente
from empleado.models import Sucursal, Empleado
from usuario.models import Usuario
from venta.models import Venta
from model_utils.managers import InheritanceManager


class Caja(models.Model):
    class Meta:
        verbose_name = 'Caja'
        verbose_name_plural = 'Cajas'
        ordering = ['-id']

    MOSTRADOR = 'mostrador'
    CAJA_BANCO = 'caja_banco'
    TIPOS_CAJA = (
        (MOSTRADOR, 'Mostrador'),
        (CAJA_BANCO, 'Caja Banco'),
    )

    # Hasta ahora sólo existía "la caja del mostrador" (ventas, cobros) -`tipo` permite abrir
    # además una "Caja Banco" (un centro de fondos aparte, que no se abre/cierra todos los días:
    # junta la plata que se le retira al mostrador al final de la jornada, y de donde salen
    # Sueldos/Adelantos/Gastos/Ingresos Varios/Retiros de efectivo -ver DEC-011 y
    # caja.services.traspasar_entre_cajas). Todas las Cajas ya existentes quedan `mostrador`
    # (default), sin cambiar nada de lo que ya funcionaba.
    tipo = models.CharField(max_length=10, choices=TIPOS_CAJA, default=MOSTRADOR, verbose_name='Tipo de caja')
    fecha_inicio = models.DateTimeField(auto_now_add=True)
    fecha_fin = models.DateTimeField(blank=True, null=True)
    caja_inicial = models.DecimalField(max_digits=12, decimal_places=2, null=True, default=0, blank=True)
    caja_final = models.DecimalField(max_digits=12, decimal_places=2, null=True, default=0, blank=True)
    # Arqueo de caja: total real contado a mano por el cajero al cerrar, para cotejar contra
    # `caja_final` (el calculado a partir de los movimientos) — ver caja/services.py cerrar_caja.
    # Null mientras la caja sigue abierta (recién se carga al cerrar).
    arqueo = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, verbose_name='Arqueo de caja')
    sucursal = models.ForeignKey(Sucursal, on_delete=models.PROTECT, null=True, verbose_name='Sucursal')
    usuario = models.ForeignKey(Usuario, null=False, on_delete=models.PROTECT, verbose_name='Usuario')

    def __str__(self):
        return f'{self.sucursal} - {self.get_tipo_display()}'


class MovimientoCaja(models.Model):
    class Meta:
        verbose_name = 'Movimiento de Caja'
        verbose_name_plural = 'Movimientos de Caja'
        ordering = ['-id']
    objects = InheritanceManager()

    fecha = models.DateTimeField(auto_now=True)
    usuario = models.ForeignKey(Usuario, null=False, on_delete=models.PROTECT, verbose_name='Usuario')
    importe = models.DecimalField(max_digits=12, decimal_places=2, default=0, blank=True)
    cerrado = models.BooleanField(default=False)
    sucursal = models.ForeignKey(Sucursal, on_delete=models.CASCADE, null=True, verbose_name='Sucursal')
    # blank=True a propósito, aunque `clean()` (abajo) siempre termina asignando una Caja real
    # antes de guardar: sin esto, `full_clean()` (Model.save() la llama siempre, ver abajo)
    # rechaza el objeto por "este campo no puede estar vacío" en el paso `clean_fields()`, que
    # corre ANTES que `clean()` y no se entera de que `clean()` lo completa después -bug real
    # preexistente que rompía cualquier alta que no pasara `caja` a mano (Django Admin, que
    # nunca lo setea -ver `caja/admin.py`-, estuvo roto por esto desde siempre sin que ningún
    # test lo hubiera ejercido con un alta exitosa).
    caja = models.ForeignKey(Caja, on_delete=models.PROTECT, null=True, blank=True, verbose_name='Caja')
    tipo = models.CharField(max_length=7, choices=TIPOS_MOVIMIENTO_CAJA, verbose_name='Tipo')
    # Sólo lo usa caja.services.traspasar_entre_cajas: enlaza el RetiroEfectivo (egreso, caja
    # origen) con el Ingreso (ingreso, caja destino) que juntos arman UN traspaso -para que
    # quede trazable como una sola operación y no dos movimientos sueltos que coinciden en
    # monto de casualidad. Mismo patrón que `inventario.MovimientoInterno.movimiento_relacionado`
    # (app legacy, no relacionada) para pares de movimientos ligados entre sí.
    movimiento_relacionado = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Movimiento relacionado',
    )


    def clean(self):
        if self.importe <= 0.0:
            raise ValidationError("El importe del movimiento tiene que ser mayor que Cero")
        try:
            if self.caja_id:
                # Ya viene explícito (caja.services._crear_movimiento_caja/
                # traspasar_entre_cajas eligen la Caja de antemano) -sólo se valida que siga
                # abierta, sin pisarlo: antes esto SIEMPRE se sobreescribía con "la última Caja
                # de la sucursal" sin mirar el tipo, lo que habría mandado cualquier movimiento
                # (incluido un traspaso a la Caja Banco) de vuelta al mostrador apenas existiera
                # más de una Caja por sucursal.
                self.caja.refresh_from_db()
            else:
                # Sin caja explícita (alta vía Django Admin, que no la setea -ver
                # caja/admin.py- o cualquier otro caller viejo): el tipo de Caja que le toca por
                # default depende de QUÉ es este movimiento, no de la sucursal sola -ver
                # DEC-011. Un CobroVenta es la única plata que entra por una venta real, va al
                # mostrador como siempre; cualquier otra cosa (Sueldo/Adelanto/Ingreso/
                # RetiroEfectivo/Gasto) es un movimiento de "administración" que no tiene por
                # qué salir del cajón de ventas -va a la Caja Banco. `isinstance` funciona acá
                # porque `self` ya es la instancia concreta (CobroVenta, Sueldo, etc.) cuando
                # `save()` corre sobre ella -no sobre MovimientoCaja genérico.
                tipo_caja_default = Caja.MOSTRADOR if isinstance(self, CobroVenta) else Caja.CAJA_BANCO
                # Antes: `Caja.objects.latest('id')` tomaba la última caja creada en TODO el
                # sistema, sin filtrar por sucursal. Con más de una sucursal operando cajas
                # simultáneamente eso podía atar el movimiento a la caja de OTRA sucursal, o
                # directamente bloquear el cobro en todas si la última caja creada
                # globalmente estaba cerrada aunque la de esta sucursal siguiera abierta.
                # Corregido para tomar la última caja DE LA SUCURSAL del movimiento — ver
                # docs/modernizacion/SISTEMA_ACTUAL.md §15.8 y DECISIONES.md.
                cajas = (
                    Caja.objects.filter(sucursal=self.sucursal, tipo=tipo_caja_default)
                    if self.sucursal_id else Caja.objects.filter(tipo=tipo_caja_default)
                )
                self.caja = cajas.latest('id')
            if self.caja.fecha_fin:
                raise ValidationError("La Caja se encuentra Cerrada")
        except Exception as e:
            raise ValidationError("La Caja se encuentra Cerrada")

    def save(self, *args, **kwargs):
        self.full_clean()
        super(MovimientoCaja, self).save(*args, **kwargs)

    def __str__(self):
        return f'{self.sucursal}'

    def clase(self):
        try:
            if self.cobroventa:
                return 'Cobro de Venta'
        except:
            pass
        try:
            if self.sueldo:
                return 'Sueldo'
        except:
            pass
        try:
            if self.adelanto:
                return 'Adelanto'
        except:
            pass
        try:
            if self.ingreso:
                return 'Ingreso'
        except:
            pass
        try:
            if self.retiroefectivo:
                return 'Retiro de Efectivo'
        except:
            pass
        try:
            if self.gasto:
                return 'Gasto'
        except:
            pass
    clase.short_description = 'Movimiento'



class TipoIngreso(models.Model):
    class Meta:
        verbose_name = 'Tipo de Ingreso'
        verbose_name_plural = 'Tipos de Ingreso'
        ordering = ['-id']

    descripcion = models.CharField(max_length=30, verbose_name='Descripcion', unique=True)

    def __str__(self):
        return f'{self.descripcion}'


class TipoGasto(models.Model):
    class Meta:
        verbose_name = 'Tipo de Gasto'
        verbose_name_plural = 'Tipos de Gasto'
        ordering = ['-id']

    descripcion = models.CharField(max_length=30, verbose_name='Descripcion', unique=True)

    def __str__(self):
        return f'{self.descripcion}'


class CobroVenta(MovimientoCaja):
    class Meta:
        db_table = 'caja_movimientocaja_cobroventa'
        verbose_name = 'Cobro de Venta'
        verbose_name_plural = 'Cobros de Venta'
        ordering = ['-id']

    venta = models.ForeignKey(Venta, on_delete=models.PROTECT, null=True, verbose_name='Venta')

    def __str__(self):
        return f'{self.venta}'


class Sueldo(MovimientoCaja):
    class Meta:
        db_table = 'caja_movimientocaja_sueldo'
        verbose_name = 'Sueldo'
        verbose_name_plural = 'Sueldos'
        ordering = ['-id']

    descripcion = models.CharField(max_length=30, verbose_name='Descripcion')
    empleado = models.ForeignKey(Empleado, on_delete=models.PROTECT, null=True, verbose_name='Empleado')

    def __str__(self):
        return f'{self.descripcion}'

    def clase(self):
        return 'Sueldo'


class Adelanto(MovimientoCaja):
    class Meta:
        db_table = 'caja_movimientocaja_adelanto'
        verbose_name = 'Adelanto'
        verbose_name_plural = 'Adelantos'
        ordering = ['-id']

    descripcion = models.CharField(max_length=30, verbose_name='Descripcion')
    empleado = models.ForeignKey('empleado.Empleado', on_delete=models.PROTECT, null=True, verbose_name='Empleado')

    def __str__(self):
        return f'{self.descripcion}'


class Ingreso(MovimientoCaja):
    class Meta:
        db_table = 'caja_movimientocaja_ingreso'
        verbose_name = 'Ingreso'
        verbose_name_plural = 'Ingresos'
        ordering = ['-id']

    tipo_ingreso = models.ForeignKey(TipoIngreso, on_delete=models.PROTECT, null=True, verbose_name='Tipo de Ingreso')
    concepto = models.CharField(max_length=30, verbose_name='Concepto')

    def __str__(self):
        return f'{self.concepto}'


class RetiroEfectivo(MovimientoCaja):
    class Meta:
        db_table = 'caja_movimientocaja_retiroefectivo'
        verbose_name = 'Retiro de Efectivo'
        verbose_name_plural = 'Retiros de Efectivo'
        ordering = ['-id']

    concepto = models.CharField(max_length=30, verbose_name='Concepto')

    def __str__(self):
        return f'{self.concepto}'


class Gasto(MovimientoCaja):
    class Meta:
        db_table = 'caja_movimientocaja_gasto'
        verbose_name = 'Gasto'
        verbose_name_plural = 'Gastos'
        ordering = ['-id']

    tipo_gasto = models.ForeignKey(TipoGasto, on_delete=models.PROTECT, null=True, verbose_name='Tipo de Gasto')
    concepto = models.CharField(max_length=30, verbose_name='Concepto')
    medio_pago = models.CharField(max_length=20, choices=MEDIOS_PAGO_GASTO, verbose_name='Medio de pago')
    # Datos del comprobante del proveedor, opcionales -no todo gasto tiene una factura con IVA
    # discriminado (ej. un gasto informal, o un ticket sin desglose).
    alicuota_iva = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True, verbose_name='Alícuota de IVA',
    )
    monto_iva = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, verbose_name='Monto de IVA')
    numero_factura = models.CharField(max_length=20, null=True, blank=True, verbose_name='Número de factura')

    def __str__(self):
        return f'{self.tipo_gasto}'



class TarjetaDeCredito(models.Model):
    class Meta:
        db_table = 'tarjeta_de_credito'
        verbose_name = 'Tarjeta de Credito'
        verbose_name_plural = 'Tarjetas de Credito'

    nombre = models.CharField(max_length=30, null=False, verbose_name='Nombre Tarjeta de Credito')
    banco = models.CharField(max_length=30, null=True, verbose_name='Banco Tarjeta')

    def __str__(self):
        return f'{self.nombre}'


class PlanTarjetaDeCredito(models.Model):
    class Meta:
        db_table = 'plan_tarjeta_de_credito'
        verbose_name = 'Plan Tarjeta de Credito'
        verbose_name_plural = 'Planes Tarjetas de Credito'

    tarjeta = models.ForeignKey(TarjetaDeCredito, null=False, on_delete=models.PROTECT,
                                verbose_name='Tarjeta de Credito')
    nombre_plan = models.CharField(max_length=75, null=False, verbose_name='Nombre del Plan')
    interes = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name='Interes')
    es_vale = models.BooleanField(default=False, verbose_name="Es Vale?")

    def __str__(self):
        return f'{self.nombre_plan}'


class CuponPagoTarjeta(models.Model):
    class Meta:
        verbose_name = 'Cupon de Pago Tarjeta'
        verbose_name_plural = 'Cupones de Pago Tarjetas'
        ordering = ['-id']

    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, null=True, verbose_name='Cliente')
    plan_tarjeta = models.ForeignKey(PlanTarjetaDeCredito, on_delete=models.PROTECT, null=False,
                                     verbose_name='Plan Tarjeta')
    numero_tarjeta = models.CharField(max_length=16, null=True, blank=True, verbose_name='Numero de Tarjeta')
    importe = models.DecimalField(max_digits=12, decimal_places=2, default=0, null=False, verbose_name='Importe Pago')
    recargo = models.DecimalField(max_digits=12, decimal_places=2, default=0, null=False, verbose_name='Recargo')
    importe_con_recargo = models.DecimalField(max_digits=12, decimal_places=2, default=0, null=False,
                                              verbose_name='Importe con Recargo')
    numero_cupon = models.CharField(null=True, blank=True, max_length=10, verbose_name='Numero de Cupon')
    lote = models.CharField(null=True, blank=True, max_length=10, verbose_name='Lote')
    fecha = models.DateTimeField(auto_now=True, verbose_name='Fecha')
    venta = models.ForeignKey(Venta, on_delete=models.PROTECT, blank=True, null=True, verbose_name='Venta')
    observaciones = models.CharField(max_length=100, null=True, blank=True, verbose_name='Observaciones')

    def __str__(self):
        return f'{self.cliente}'
    
class Banco(models.Model):
    class Meta:
        verbose_name = 'Banco'
        verbose_name_plural = 'Bancos'
        ordering = ['nombre']

    nombre = models.CharField(max_length=60, unique=True, verbose_name='Nombre')

    def __str__(self):
        return self.nombre


class PagoTransferencia(models.Model):
    class Meta:
        verbose_name = 'Pago Con Tranferencia'
        verbose_name_plural = 'Pagos Con Tranferencia'
        ordering = ['-id']

    importe = models.DecimalField(max_digits=12, decimal_places=2, default=0, null=False,
                                              verbose_name='Importe')
    nombre = models.CharField(max_length=40, null=True, blank=True, verbose_name='Nombre')
    apellido = models.CharField(max_length=30, null=True, blank=True, verbose_name='Apellido')
    documento_identidad = models.CharField(max_length=12, verbose_name='Documento Identidad')
    banco = models.ForeignKey(Banco, on_delete=models.PROTECT, null=True, blank=True, verbose_name='Banco')
    fecha = models.DateTimeField(auto_now=True, verbose_name='Fecha')
    venta = models.ForeignKey(Venta, on_delete=models.PROTECT, blank=True, null=True, verbose_name='Venta')
    observaciones = models.CharField(max_length=100, null=True, blank=True, verbose_name='Observaciones')

    def __str__(self):
        return "{} {}".format(self.nombre, self.apellido)


class PagoQr(models.Model):
    class Meta:
        verbose_name = 'Pago Con QR'
        verbose_name_plural = 'Pagos Con QR'
        ordering = ['-id']

    importe = models.DecimalField(max_digits=12, decimal_places=2, default=0, null=False, verbose_name='Importe')
    nombre = models.CharField(max_length=40, null=True, blank=True, verbose_name='Nombre')
    apellido = models.CharField(max_length=30, null=True, blank=True, verbose_name='Apellido')
    documento_identidad = models.CharField(max_length=12, verbose_name='Documento Identidad')
    banco = models.ForeignKey(Banco, on_delete=models.PROTECT, null=True, blank=True, verbose_name='Banco')
    fecha = models.DateTimeField(auto_now=True, verbose_name='Fecha')
    venta = models.ForeignKey(Venta, on_delete=models.PROTECT, blank=True, null=True, verbose_name='Venta')
    observaciones = models.CharField(max_length=100, null=True, blank=True, verbose_name='Observaciones')

    def __str__(self):
        return "{} {}".format(self.nombre, self.apellido)