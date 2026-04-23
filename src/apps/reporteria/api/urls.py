from django.urls import path

from .views import (
    DashboardResumenView, BancosListView, CarteraListView, LogEnvioListView,
    CarteraFacturasView, CarteraCiudadesView, CarteraProximosVencimientosView,
    CarteraAnalisisIAView, CarteraComercialView, CarteraGruposView, CarteraRegionesView,
    DashboardBancosView, DashboardTesoreriaView,
    EnviarReporteCarteraView, DestinatariosCarteraView, DestinatarioCarteraDetailView,
    GruposEmpresarialesView, GrupoEmpresarialDetailView, MiembrosGrupoView,
    SaldoFavorListView, SaldoFavorClienteView, CarteraPorAsesorView,
)

urlpatterns = [
    path("dashboard/resumen/", DashboardResumenView.as_view(), name="dashboard-resumen"),
    path("dashboard/bancos/", DashboardBancosView.as_view(), name="dashboard-bancos"),
    path("dashboard/tesoreria/", DashboardTesoreriaView.as_view(), name="dashboard-tesoreria"),
    path("bancos/", BancosListView.as_view(), name="bancos-list"),
    path("cartera/", CarteraListView.as_view(), name="cartera-list"),
    path("cartera/facturas/", CarteraFacturasView.as_view(), name="cartera-facturas"),
    path("cartera/ciudades/", CarteraCiudadesView.as_view(), name="cartera-ciudades"),
    path("cartera/proximos-vencimientos/", CarteraProximosVencimientosView.as_view(), name="cartera-proximos"),
    path("cartera/analisis-ia/", CarteraAnalisisIAView.as_view(), name="cartera-analisis-ia"),
    path("cartera/comerciales/", CarteraComercialView.as_view(), name="cartera-comerciales"),
    path("cartera/grupos/", CarteraGruposView.as_view(), name="cartera-grupos"),
    path("cartera/regiones/", CarteraRegionesView.as_view(), name="cartera-regiones"),
    path("cartera/enviar-reporte/", EnviarReporteCarteraView.as_view(), name="cartera-enviar-reporte"),
    path("cartera/destinatarios/", DestinatariosCarteraView.as_view(), name="cartera-destinatarios"),
    path("cartera/destinatarios/<uuid:pk>/", DestinatarioCarteraDetailView.as_view(), name="cartera-destinatario-detail"),
    path("grupos-empresariales/", GruposEmpresarialesView.as_view(), name="grupos-empresariales-list"),
    path("grupos-empresariales/<uuid:pk>/", GrupoEmpresarialDetailView.as_view(), name="grupos-empresariales-detail"),
    path("grupos-empresariales/<uuid:pk>/miembros/", MiembrosGrupoView.as_view(), name="grupos-miembros-list"),
    path("grupos-empresariales/<uuid:pk>/miembros/<uuid:miembro_id>/", MiembrosGrupoView.as_view(), name="grupos-miembro-detail"),
    path("cartera/saldo-favor/", SaldoFavorListView.as_view(), name="saldo-favor-list"),
    path("cartera/saldo-favor/<str:nit>/", SaldoFavorClienteView.as_view(), name="saldo-favor-cliente"),
    path("cartera/asesores/", CarteraPorAsesorView.as_view(), name="cartera-asesores"),
    path("logs/", LogEnvioListView.as_view(), name="logs-list"),
]
