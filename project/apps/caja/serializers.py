from decimal import Decimal

from rest_framework import serializers

from caja.models import (
    Adelanto,
    Banco,
    Caja,
    CuponPagoTarjeta,
    Gasto,
    Ingreso,
    PagoQr,
    PagoTransferencia,
    PlanTarjetaDeCredito,
    RetiroEfectivo,
    Sueldo,
    TarjetaDeCredito,
    TipoGasto,
    TipoIngreso,
)
from caja.utils import calcular_saldo_caja
from venta.models import Venta

# Campos que todo movimiento simple de caja (Sueldo/Adelanto/Ingreso/RetiroEfectivo/Gasto)
# expone de sólo lectura: los pone el servidor (caja/services.py), nunca el cliente.
CAMPOS_MOVIMIENTO_CAJA_SOLO_LECTURA = ('id', 'fecha', 'usuario', 'usuario_username', 'cerrado')


class BancoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Banco
        fields = ('id', 'nombre')


class TarjetaDeCreditoSerializer(serializers.ModelSerializer):
    class Meta:
        model = TarjetaDeCredito
        fields = ('id', 'nombre', 'banco')


class PlanTarjetaDeCreditoSerializer(serializers.ModelSerializer):
    tarjeta_nombre = serializers.CharField(source='tarjeta.nombre', read_only=True)

    class Meta:
        model = PlanTarjetaDeCredito
        fields = ('id', 'tarjeta', 'tarjeta_nombre', 'nombre_plan', 'interes', 'es_vale')


class CajaSerializer(serializers.ModelSerializer):
    usuario_username = serializers.CharField(source='usuario.username', read_only=True)
    sucursal_nombre = serializers.CharField(source='sucursal.nombre', read_only=True)
    # Reutiliza el mismo cálculo que el Admin/JS legacy (caja.utils.calcular_saldo_caja), no se
    # duplica la fórmula acá — especificaciones.md §14.
    saldo_actual = serializers.SerializerMethodField()

    class Meta:
        model = Caja
        fields = (
            'id',
            'tipo',
            'sucursal',
            'sucursal_nombre',
            'usuario',
            'usuario_username',
            'fecha_inicio',
            'fecha_fin',
            'caja_inicial',
            'caja_final',
            'arqueo',
            'saldo_actual',
        )
        # Todo de sólo lectura: abrir/cerrar son las acciones dedicadas del ViewSet (no un
        # create()/update() de CRUD genérico), igual criterio que `venta`.
        read_only_fields = fields

    def get_saldo_actual(self, obj):
        return str(calcular_saldo_caja(obj))


class TipoIngresoSerializer(serializers.ModelSerializer):
    class Meta:
        model = TipoIngreso
        fields = ('id', 'descripcion')


class TipoGastoSerializer(serializers.ModelSerializer):
    class Meta:
        model = TipoGasto
        fields = ('id', 'descripcion')


class AdelantoSerializer(serializers.ModelSerializer):
    usuario_username = serializers.CharField(source='usuario.username', read_only=True)
    empleado_nombre = serializers.CharField(source='empleado.persona.obtener_nombre_completo', read_only=True)
    importe = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))

    class Meta:
        model = Adelanto
        fields = CAMPOS_MOVIMIENTO_CAJA_SOLO_LECTURA + ('descripcion', 'importe', 'empleado', 'empleado_nombre')
        read_only_fields = CAMPOS_MOVIMIENTO_CAJA_SOLO_LECTURA


class SueldoSerializer(serializers.ModelSerializer):
    usuario_username = serializers.CharField(source='usuario.username', read_only=True)
    empleado_nombre = serializers.CharField(source='empleado.persona.obtener_nombre_completo', read_only=True)
    importe = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))

    class Meta:
        model = Sueldo
        fields = CAMPOS_MOVIMIENTO_CAJA_SOLO_LECTURA + ('descripcion', 'importe', 'empleado', 'empleado_nombre')
        read_only_fields = CAMPOS_MOVIMIENTO_CAJA_SOLO_LECTURA


class IngresoSerializer(serializers.ModelSerializer):
    usuario_username = serializers.CharField(source='usuario.username', read_only=True)
    tipo_ingreso_descripcion = serializers.CharField(source='tipo_ingreso.descripcion', read_only=True)
    importe = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))

    class Meta:
        model = Ingreso
        fields = CAMPOS_MOVIMIENTO_CAJA_SOLO_LECTURA + (
            'concepto', 'importe', 'tipo_ingreso', 'tipo_ingreso_descripcion',
        )
        read_only_fields = CAMPOS_MOVIMIENTO_CAJA_SOLO_LECTURA


class RetiroEfectivoSerializer(serializers.ModelSerializer):
    usuario_username = serializers.CharField(source='usuario.username', read_only=True)
    importe = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))

    class Meta:
        model = RetiroEfectivo
        fields = CAMPOS_MOVIMIENTO_CAJA_SOLO_LECTURA + ('concepto', 'importe')
        read_only_fields = CAMPOS_MOVIMIENTO_CAJA_SOLO_LECTURA


class GastoSerializer(serializers.ModelSerializer):
    usuario_username = serializers.CharField(source='usuario.username', read_only=True)
    tipo_gasto_descripcion = serializers.CharField(source='tipo_gasto.descripcion', read_only=True)
    importe = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    # alicuota_iva/monto_iva/numero_factura son opcionales (ver Gasto en models.py: null=True,
    # blank=True) -no todo gasto tiene un comprobante del proveedor con IVA discriminado.
    alicuota_iva = serializers.DecimalField(
        max_digits=6, decimal_places=2, min_value=Decimal('0'), required=False, allow_null=True,
    )
    monto_iva = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal('0'), required=False, allow_null=True,
    )

    class Meta:
        model = Gasto
        fields = CAMPOS_MOVIMIENTO_CAJA_SOLO_LECTURA + (
            'concepto', 'importe', 'tipo_gasto', 'tipo_gasto_descripcion', 'medio_pago',
            'alicuota_iva', 'monto_iva', 'numero_factura',
        )
        read_only_fields = CAMPOS_MOVIMIENTO_CAJA_SOLO_LECTURA


class CuponPagoTarjetaSerializer(serializers.ModelSerializer):
    cliente_nombre = serializers.CharField(source='cliente.persona.obtener_nombre_completo', read_only=True)
    plan_nombre = serializers.CharField(source='plan_tarjeta.nombre_plan', read_only=True)
    tarjeta_nombre = serializers.CharField(source='plan_tarjeta.tarjeta.nombre', read_only=True)

    class Meta:
        model = CuponPagoTarjeta
        fields = (
            'id',
            'cliente',
            'cliente_nombre',
            'plan_tarjeta',
            'plan_nombre',
            'tarjeta_nombre',
            'numero_tarjeta',
            'importe',
            'recargo',
            'importe_con_recargo',
            'numero_cupon',
            'lote',
            'fecha',
            'venta',
            'observaciones',
        )
        # Sólo lectura: se crean exclusivamente vía CajaViewSet.cobrar_venta (recargo
        # recalculado en servidor) — ver caja/services.py.
        read_only_fields = fields


class PagoTransferenciaSerializer(serializers.ModelSerializer):
    banco_nombre = serializers.CharField(source='banco.nombre', read_only=True)

    class Meta:
        model = PagoTransferencia
        fields = (
            'id',
            'importe',
            'nombre',
            'apellido',
            'documento_identidad',
            'banco',
            'banco_nombre',
            'fecha',
            'venta',
            'observaciones',
        )
        read_only_fields = fields


class PagoQrSerializer(serializers.ModelSerializer):
    banco_nombre = serializers.CharField(source='banco.nombre', read_only=True)

    class Meta:
        model = PagoQr
        fields = (
            'id',
            'importe',
            'nombre',
            'apellido',
            'documento_identidad',
            'banco',
            'banco_nombre',
            'fecha',
            'venta',
            'observaciones',
        )
        read_only_fields = fields


# --- Entrada de CajaViewSet.cobrar_venta (no son ModelSerializer: no persisten solas) ---

class PagoEfectivoInputSerializer(serializers.Serializer):
    importe = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))


class PagoTarjetaInputSerializer(serializers.Serializer):
    plan_tarjeta = serializers.PrimaryKeyRelatedField(queryset=PlanTarjetaDeCredito.objects.all())
    numero_tarjeta = serializers.CharField(max_length=16, required=False, allow_blank=True)
    importe = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    numero_cupon = serializers.CharField(max_length=10, required=False, allow_blank=True, allow_null=True)
    lote = serializers.CharField(max_length=10, required=False, allow_blank=True, allow_null=True)
    observaciones = serializers.CharField(max_length=100, required=False, allow_blank=True, allow_null=True)
    # Nota: `recargo`/`importe_con_recargo` NO se reciben acá a propósito — se recalculan en
    # servidor a partir de `plan_tarjeta.interes` (caja/services.py), nunca se confían del
    # frontend (SISTEMA_ACTUAL.md §15.5).


class PagoCuentaCorrienteInputSerializer(serializers.Serializer):
    importe = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    observaciones = serializers.CharField(max_length=40, required=False, allow_blank=True, allow_null=True)


class PagoTransferenciaInputSerializer(serializers.Serializer):
    importe = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    nombre = serializers.CharField(max_length=40, required=False, allow_blank=True, allow_null=True)
    apellido = serializers.CharField(max_length=30, required=False, allow_blank=True, allow_null=True)
    documento_identidad = serializers.CharField(max_length=12)
    banco = serializers.PrimaryKeyRelatedField(queryset=Banco.objects.all(), required=False, allow_null=True)
    observaciones = serializers.CharField(max_length=100, required=False, allow_blank=True, allow_null=True)


class PagoQrInputSerializer(serializers.Serializer):
    importe = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    nombre = serializers.CharField(max_length=40, required=False, allow_blank=True, allow_null=True)
    apellido = serializers.CharField(max_length=30, required=False, allow_blank=True, allow_null=True)
    documento_identidad = serializers.CharField(max_length=12)
    banco = serializers.PrimaryKeyRelatedField(queryset=Banco.objects.all(), required=False, allow_null=True)
    observaciones = serializers.CharField(max_length=100, required=False, allow_blank=True, allow_null=True)


class CerrarCajaInputSerializer(serializers.Serializer):
    """Body de `CajaViewSet.cerrar`: el arqueo de caja (conteo físico) que el cajero cargó a
    mano — ver caja/services.py `cerrar_caja`."""
    arqueo = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0'))


class AbrirCajaInputSerializer(serializers.Serializer):
    """Body opcional de `CajaViewSet.abrir`: `tipo` default mostrador (lo que ya hacía antes de
    que existiera la Caja Banco, ver DEC-011) -el frontend que todavía no sabe de esto
    sigue abriendo la de siempre sin tener que mandar nada."""
    tipo = serializers.ChoiceField(choices=Caja.TIPOS_CAJA, default=Caja.MOSTRADOR)


class TraspasarCajaInputSerializer(serializers.Serializer):
    """Body de `CajaViewSet.traspasar` — ver caja/services.py `traspasar_entre_cajas`."""
    tipo_origen = serializers.ChoiceField(choices=Caja.TIPOS_CAJA)
    tipo_destino = serializers.ChoiceField(choices=Caja.TIPOS_CAJA)
    importe = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    observaciones = serializers.CharField(max_length=30, required=False, allow_blank=True, default='')


class CobrarVentaInputSerializer(serializers.Serializer):
    venta = serializers.PrimaryKeyRelatedField(queryset=Venta.objects.all())
    pagos_efectivo = PagoEfectivoInputSerializer(many=True, required=False, default=list)
    pagos_tarjeta = PagoTarjetaInputSerializer(many=True, required=False, default=list)
    pagos_cuenta_corriente = PagoCuentaCorrienteInputSerializer(many=True, required=False, default=list)
    pagos_transferencia = PagoTransferenciaInputSerializer(many=True, required=False, default=list)
    pagos_qr = PagoQrInputSerializer(many=True, required=False, default=list)

    def validate(self, attrs):
        if not any([
            attrs.get('pagos_efectivo'),
            attrs.get('pagos_tarjeta'),
            attrs.get('pagos_cuenta_corriente'),
            attrs.get('pagos_transferencia'),
            attrs.get('pagos_qr'),
        ]):
            raise serializers.ValidationError('Debe incluir al menos un medio de pago.')
        return attrs
