from django.core.management.base import BaseCommand
from django.db.models import Q

from apps.saint_sync.models import StagingCliente, StagingFactura, StagingMovimiento


class Command(BaseCommand):
    help = "Valida calidad de staging Saint y descarta IDs vacios o montos negativos."

    def add_arguments(self, parser):
        parser.add_argument(
            "--aplicar",
            action="store_true",
            help="Si se envia, elimina fisicamente los registros invalidos detectados.",
        )

    def _q_id_vacio(self, field_name):
        return Q(**{f"{field_name}__isnull": True}) | Q(**{field_name: ""})

    def handle(self, *args, **options):
        aplicar = options["aplicar"]

        clientes_invalidos = StagingCliente.objects.filter(self._q_id_vacio("cod_cliente"))
        facturas_invalidas = StagingFactura.objects.filter(self._q_id_vacio("numerod") | Q(monto__lt=0))
        movimientos_invalidos = StagingMovimiento.objects.filter(self._q_id_vacio("referencia") | Q(monto__lt=0))

        total_invalidos = (
            clientes_invalidos.count() + facturas_invalidas.count() + movimientos_invalidos.count()
        )

        self.stdout.write("Resultado Data Quality - Staging Saint")
        self.stdout.write(f"- Clientes invalidos: {clientes_invalidos.count()}")
        self.stdout.write(f"- Facturas invalidas: {facturas_invalidas.count()}")
        self.stdout.write(f"- Movimientos invalidos: {movimientos_invalidos.count()}")
        self.stdout.write(f"- Total invalidos: {total_invalidos}")

        if aplicar:
            c = clientes_invalidos.delete()[0]
            f = facturas_invalidas.delete()[0]
            m = movimientos_invalidos.delete()[0]
            self.stdout.write(self.style.SUCCESS("Registros invalidos descartados correctamente."))
            self.stdout.write(f"- Eliminados clientes: {c}")
            self.stdout.write(f"- Eliminados facturas: {f}")
            self.stdout.write(f"- Eliminados movimientos: {m}")
