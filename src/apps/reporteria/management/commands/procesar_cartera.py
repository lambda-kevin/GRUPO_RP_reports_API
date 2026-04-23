"""
Comando maestro para ejecutar flujo completo de cartera
Saint → Staging → Snapshots → Listo para API

Uso: python manage.py procesar_cartera
"""
from django.core.management.base import BaseCommand
from django.core.management import call_command
from django.utils import timezone


class Command(BaseCommand):
    help = 'Ejecuta flujo completo: Saint → Staging → Snapshots'
    
    def add_arguments(self, parser):
        parser.add_argument(
            '--skip-sync',
            action='store_true',
            help='Saltar sincronización con Saint (usar datos staging existentes)',
        )
    
    def handle(self, *args, **options):
        self.stdout.write(self.style.MIGRATE_HEADING('=' * 70))
        self.stdout.write(self.style.MIGRATE_HEADING('  🚀 PROCESAMIENTO COMPLETO DE CARTERA'))
        self.stdout.write(self.style.MIGRATE_HEADING('=' * 70))
        self.stdout.write(f'\nInicio: {timezone.now().strftime("%Y-%m-%d %H:%M:%S")}\n')
        
        skip_sync = options.get('skip_sync', False)
        
        try:
            # Paso 1: Sincronizar desde Saint
            if not skip_sync:
                self.stdout.write(self.style.MIGRATE_LABEL('\n📥 PASO 1: Extracción desde Saint'))
                self.stdout.write('-' * 70)
                call_command('sync_saint')
            else:
                self.stdout.write(self.style.WARNING('\n⏭️  PASO 1: Omitido (--skip-sync)'))
            
            # Paso 2: Consolidar a snapshots
            self.stdout.write(self.style.MIGRATE_LABEL('\n\n📊 PASO 2: Consolidación a Snapshots'))
            self.stdout.write('-' * 70)
            call_command('consolidar_cartera')
            
            # Resumen final
            self.stdout.write('\n' + '=' * 70)
            self.stdout.write(self.style.SUCCESS('✅ PROCESAMIENTO COMPLETADO'))
            self.stdout.write('=' * 70)
            self.stdout.write(f'Fin: {timezone.now().strftime("%Y-%m-%d %H:%M:%S")}\n')
            
            self.stdout.write(self.style.SUCCESS('\n🎯 Datos listos para consumir en:'))
            self.stdout.write('   • API: GET /api/cartera/')
            self.stdout.write('   • Frontend: CarteraFinal.tsx\n')
            
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'\n\n❌ ERROR DURANTE PROCESAMIENTO'))
            self.stdout.write(self.style.ERROR(f'   {str(e)}\n'))
            raise
