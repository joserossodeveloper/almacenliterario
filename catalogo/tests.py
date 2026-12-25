import io
import json
from datetime import timedelta
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from anuncios.models import Anuncio
from catalogo import enlaces, feeds, servicios
from cuentas.models import Entrada, Historial, Notificacion, Seguimiento, Usuario

from . import discord
from .models import (
    Aviso, BusquedaFallida, Canal, ClicDia, Etiqueta, Genero, Grupo, Lanzamiento, Lista, Miembro, Novela, Persona,
    Peticion, PorAnunciar, Resena, SolicitudGrupo, Traduccion,
)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.ana = Usuario.objects.create_user("ana", "ana@example.com", "clave-larga-1")
        self.beto = Usuario.objects.create_user("beto", "beto@example.com", "clave-larga-2")
        self.jefa = Usuario.objects.create_superuser("jefa", "jefa@example.com", "clave-larga-3")
        self.grupo = Grupo.objects.create(nombre="Linterna")
        self.n = Novela.objects.create(titulo="Corazón de sal", sinopsis="Una sinopsis.")
        self.caps = [Lanzamiento.objects.create(
            novela=self.n, grupo=self.grupo, capitulo=c, url=f"https://example.com/{c}")
            for c in (1, 2, 3)]

    def estante(self, **datos):
        return self.client.post(reverse("estante_guardar", args=[self.n.slug]), datos)


class Paginas(TestCase):
    """Recorre el sitio entero con los datos de demostración."""

    @classmethod
    def setUpTestData(cls):
        with override_settings(DEBUG=True):
            call_command("datos_demo", verbosity=0)
        cls.jefa = Usuario.objects.create_superuser("jefa", "j@example.com", "clave-larga-3")

    def rutas(self):
        n = Novela.objects.first()
        fijas = ["inicio", "generos", "manifiesto", "explorar", "clasificacion", "grupos", "listas", "peticiones", "aviso", "privacidad",
                 "condiciones", "derechos", "para_grupos", "robots", "sitemap"]
        yield from (reverse(r) for r in fijas)
        yield from (reverse("clasificacion_periodo", args=[p]) for p in ("mes", "siempre", "nota"))
        for m in (Novela, Genero, Etiqueta, Persona, Grupo, Lista):
            yield m.objects.first().get_absolute_url()
        yield Novela.objects.filter(relaciones__isnull=False).first().get_absolute_url()
        yield reverse("perfil", args=["demo_olmo"])
        yield f"{n.get_absolute_url()}?grupo={Grupo.objects.first().slug}&p=2"
        yield "/explorar/?q=te&g=comedia&gx=horror&orden=nota&caps=5&nota=3.5&etiqueta=cocina&modo=o"
        yield "/explorar/?g=noexiste&nota=abc&caps=-3&orden=zzz&p=999"
        yield "/sugerencias/?q=lluvia"

    def test_anonimo(self):
        for r in self.rutas():
            with self.subTest(r):
                self.assertEqual(self.client.get(r).status_code, 200)
        for r in ("entrar", "registro", "password_reset", "password_reset_done", "password_reset_complete"):
            self.assertEqual(self.client.get(reverse(r)).status_code, 200, r)

    def test_con_cuenta(self):
        self.client.force_login(self.jefa)
        slug = Novela.objects.first().slug
        self.client.post(reverse("estante_guardar", args=[slug]), {"capitulo": "3", "nota": "4"})
        extra = [reverse(r) for r in ("mi_estante", "ajustes", "password_change", "lista_nueva",
                                      "proponer_novela", "proponer_grupo", "historial",
                                      "exportar", "notificaciones", "siguiendo", "filtros", "panel",
                                      "para_ti", "resumen", "importar", "importar_novelas", "plantilla_novelas")]
        extra += [reverse(r, args=[slug]) for r in ("resena_editar", "proponer_capitulo")]
        extra += [reverse("mi_estante") + "?estado=todo&orden=nota", "/?mias=1"]
        extra += [reverse(f"admin:{a}_changelist") for a in (
            "catalogo_novela", "catalogo_lanzamiento", "catalogo_grupo", "catalogo_aviso",
            "catalogo_resena", "cuentas_usuario", "anuncios_anuncio")]
        extra += [reverse("admin:catalogo_novela_add"), reverse("admin:anuncios_anuncio_add")]
        for r in [*self.rutas(), *extra]:
            with self.subTest(r):
                self.assertEqual(self.client.get(r).status_code, 200)

    def test_404(self):
        self.assertContains(self.client.get("/novela/nada/"), "No está en el almacén", status_code=404)

    def test_sitemap_usa_el_dominio_configurado(self):
        self.assertContains(self.client.get("/sitemap.xml"), "localhost:8000/novela/")


class Catalogo(Base):
    def test_contadores(self):
        self.n.refresh_from_db()
        self.assertEqual((self.n.num_lanzamientos, self.n.ultimo_capitulo), (3, 3))
        self.caps[2].delete()
        self.n.refresh_from_db()
        self.assertEqual((self.n.num_lanzamientos, self.n.ultimo_capitulo), (2, 2))

    def test_busqueda_sin_acentos_y_por_autor(self):
        self.n.autores.add(Persona.objects.create(nombre="Inés Núñez"))
        for q in ("corazon", "SAL corazón", "nunez"):
            self.assertContains(self.client.get("/explorar/", {"q": q}), "Corazón de sal")
        self.assertEqual(self.client.get("/sugerencias/?q=corazon").json()["novelas"][0]["titulo"], str(self.n))

    def test_generos_incluir_y_excluir(self):
        a, b = Genero.objects.get(slug="accion"), Genero.objects.get(slug="horror")
        self.n.generos.set([a, b])
        otra = Novela.objects.create(titulo="Otra", sinopsis="x")
        otra.generos.add(a)

        def titulos(**q):
            return {n.titulo for n in self.client.get("/explorar/", q).context["pagina"]}
        self.assertEqual(titulos(g=["accion"]), {"Corazón de sal", "Otra"})
        self.assertEqual(titulos(g=["accion", "horror"]), {"Corazón de sal"})
        self.assertEqual(titulos(g=["accion", "horror"], modo="o"), {"Corazón de sal", "Otra"})
        self.assertEqual(titulos(g=["accion"], gx=["horror"]), {"Otra"})

    def test_ir_cuenta_y_redirige(self):
        for agente in ("Firefox", "Firefox", "Googlebot"):
            r = self.client.get(reverse("ir", args=[self.caps[0].pk]), headers={"user-agent": agente})
            self.assertRedirects(r, "https://example.com/1", fetch_redirect_response=False)
        self.caps[0].refresh_from_db()
        self.assertEqual(self.caps[0].clics, 1)

    def test_visitas_una_por_dia_y_sin_robots(self):
        url = self.n.get_absolute_url()
        for _ in range(3):
            self.client.get(url, headers={"user-agent": "Firefox"})
        self.client_class().get(url, headers={"user-agent": "Googlebot"})
        self.assertEqual(self.n.visitas.get().total, 1)

    def test_adulto(self):
        self.n.adulta = True
        self.n.save()
        url = self.n.get_absolute_url()
        self.assertNotContains(self.client.get("/"), "Corazón de sal")
        self.assertNotContains(self.client.get(url), "Una sinopsis.")
        self.client.post(url)
        self.assertContains(self.client.get(url), "Una sinopsis.")

    def test_capitulo_programado_no_se_ve(self):
        Lanzamiento.objects.create(novela=self.n, capitulo=99, url="https://example.com/99",
                                   fecha=timezone.now() + timedelta(days=1))
        self.assertNotContains(self.client.get("/"), "c99")
        self.assertNotContains(self.client.get(self.n.get_absolute_url()), "c99")


class Estante(Base):
    def test_guardar_novedades_y_seguir(self):
        self.client.force_login(self.ana)
        self.estante(estado="leyendo", capitulo="1", nota="4")
        e = Entrada.objects.get()
        self.assertEqual((e.capitulo, e.nota, e.nuevos), (1, 4, 2))
        self.n.refresh_from_db()
        self.assertEqual((self.n.lectores, self.n.nota_media), (1, 4))
        self.assertEqual(self.client.get("/").context["con_novedades"], 1)
        r = self.client.get(reverse("seguir_leyendo", args=[self.n.slug]))
        self.assertRedirects(r, reverse("ir", args=[self.caps[1].pk]), fetch_redirect_response=False)
        self.estante(quitar="1")
        self.n.refresh_from_db()
        self.assertEqual((self.n.lectores, self.n.notas), (0, 0))

    def test_actualizar_capitulo_conserva_estado_y_nota(self):
        self.client.force_login(self.ana)
        self.estante(estado="pausa", capitulo="1", nota="5")
        self.estante(capitulo="2")
        e = Entrada.objects.get()
        self.assertEqual((e.estado, e.nota, e.capitulo), ("pausa", 5, 2))

    def test_valores_raros(self):
        self.client.force_login(self.ana)
        for c in ("abc", "-4", "NaN", "Infinity", "9e99"):
            self.assertEqual(self.estante(capitulo=c).status_code, 302)
        self.assertFalse(Entrada.objects.exists())

    def test_no_redirige_fuera(self):
        self.client.force_login(self.ana)
        self.assertRedirects(self.estante(capitulo="1", volver="https://malo.example/"), self.n.get_absolute_url())

    def test_estante_privado(self):
        Entrada.objects.create(usuario=self.ana, novela=self.n)
        self.ana.estante_publico = False
        self.ana.save()
        self.assertNotContains(self.client.get(self.ana.get_absolute_url()), "Corazón de sal")

    def test_resena_sincroniza_nota(self):
        self.client.force_login(self.ana)
        url = reverse("resena_editar", args=[self.n.slug])
        self.client.post(url, {"nota": 2, "capitulo": 3, "texto": "No me convenció nada. " * 3})
        self.assertEqual(Entrada.objects.get().nota, 2)
        self.estante(nota="5")
        self.assertEqual(Resena.objects.get().nota, 5)

    def test_util_no_en_la_propia(self):
        r = Resena.objects.create(novela=self.n, usuario=self.ana, texto="x" * 50, nota=4)
        for u, esperado in ((self.ana, 0), (self.beto, 1), (self.beto, 0)):
            self.client.force_login(u)
            self.client.post(reverse("resena_util", args=[r.pk]))
            self.assertEqual(r.utiles.count(), esperado)

    def test_listas_solo_las_toca_su_dueno(self):
        l = Lista.objects.create(usuario=self.ana, titulo="Mía", publica=False)
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(l.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(reverse("lista_editar", args=[l.slug])).status_code, 404)
        self.client.post(reverse("lista_anadir", args=[self.n.slug]), {"lista": l.pk})
        self.assertEqual(l.items.count(), 0)
        self.client.force_login(self.ana)
        self.client.post(reverse("lista_anadir", args=[self.n.slug]), {"lista": l.pk})
        self.assertEqual(l.items.count(), 1)


class Envios(Base):
    def datos(self, **extra):
        return {"titulo": "Nueva", "nombres_autores": "Uno, Dos", "nombres_etiquetas": "Té, te, magia",
                "sinopsis": "Algo.", "tipo": "web", "origen": "zh", "estado": "curso",
                "generos": [Genero.objects.first().pk], **extra}

    def test_novela_espera_revision(self):
        self.client.force_login(self.ana)
        self.client.post(reverse("proponer_novela"), self.datos())
        n = Novela.objects.get(titulo="Nueva")
        self.assertEqual((n.revision, n.autores.count(), n.etiquetas.count()), ("pendiente", 2, 2))
        self.assertEqual(self.client.get(n.get_absolute_url()).status_code, 200)
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(n.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.post(reverse("estante_guardar", args=[n.slug])).status_code, 404)

    def test_capitulo_pendiente_y_publicar_desde_admin(self):
        self.client.force_login(self.ana)
        url = reverse("proponer_capitulo", args=[self.n.slug])
        d = {"grupo": self.grupo.pk, "capitulo": "4", "url": "https://example.com/4"}
        self.client.post(url, d)
        l = Lanzamiento.objects.get(capitulo=4)
        self.assertEqual(self.client.get(reverse("ir", args=[l.pk])).status_code, 404)
        self.assertContains(self.client.post(url, d), "ya está añadido")
        self.client.force_login(self.jefa)
        self.client.post(reverse("admin:catalogo_lanzamiento_changelist"),
                         {"action": "publicar", "_selected_action": [l.pk]})
        self.n.refresh_from_db()
        self.assertEqual(self.n.ultimo_capitulo, 4)

    def test_capitulos_en_bloque(self):
        url = reverse("proponer_capitulo", args=[self.n.slug])
        d = {"grupo": self.grupo.pk, "capitulo": "2", "hasta": "60", "url": "https://example.com/c-{n}"}
        self.client.force_login(self.ana)
        self.assertNotIn("hasta", self.client.get(url).context["form"].fields)
        self.client.force_login(self.jefa)
        self.assertContains(self.client.post(url, {**d, "url": "https://example.com/x"}), "Falta {n}")
        self.assertContains(self.client.post(url, {**d, "hasta": "9000"}), "como máximo")
        self.assertRedirects(self.client.post(url, d), self.n.get_absolute_url())
        self.n.refresh_from_db()
        self.assertEqual((self.n.num_lanzamientos, self.n.ultimo_capitulo), (60, 60))  # 2 y 3 ya estaban
        self.assertEqual(Lanzamiento.objects.get(capitulo=17).url, "https://example.com/c-17")
        self.assertEqual(len(self.client.get("/").context["pagina"]), 4)

    def test_portada_se_reduce(self):
        import tempfile
        from PIL import Image
        b = io.BytesIO()
        Image.new("RGB", (1600, 2400), "red").save(b, "JPEG")
        self.client.force_login(self.ana)
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d):
            self.client.post(reverse("proponer_novela"), self.datos(
                portada=SimpleUploadedFile("IMG 1.jpg", b.getvalue(), "image/jpeg")))
            n = Novela.objects.get(titulo="Nueva")
            self.assertTrue(n.portada.name.endswith(".webp"))
            self.assertEqual((n.portada.width, n.portada.height), (600, 900))
            nombre = n.portada.name
            n.save()
            self.assertEqual(Novela.objects.get(pk=n.pk).portada.name, nombre)

    def test_enlace_peligroso(self):
        self.client.force_login(self.jefa)
        self.client.post(reverse("proponer_capitulo", args=[self.n.slug]),
                         {"capitulo": "5", "url": "javascript:alert(1)"})
        self.assertFalse(Lanzamiento.objects.filter(capitulo=5).exists())

    def test_confiable_publica_directo(self):
        self.ana.confiable = True
        self.ana.save()
        self.client.force_login(self.ana)
        self.client.post(reverse("proponer_novela"), self.datos())
        self.assertEqual(Novela.objects.get(titulo="Nueva").revision, "publicado")

    def test_aviso_trampa_y_limite(self):
        d = {"motivo": "otro", "mensaje": "hola"}
        self.client.post("/aviso/", {**d, "sitio": "spam"})
        self.assertEqual(Aviso.objects.count(), 0)
        for _ in range(35):
            self.client.post("/aviso/", d)
        self.assertEqual(Aviso.objects.count(), 30)


class Cuentas(Base):
    def test_registro_y_correo_repetido(self):
        d = {"username": "nuevo", "email": "ANA@example.com", "password1": "Zanahoria-77", "password2": "Zanahoria-77"}
        self.assertContains(self.client.post("/cuenta/registro/", d), "Ya hay una cuenta")
        self.assertRedirects(self.client.post("/cuenta/registro/", {**d, "email": "n@example.com"}), "/explorar/")

    def test_entrar_y_limite(self):
        ok = {"username": "ana", "password": "clave-larga-1"}
        self.assertRedirects(self.client.post("/cuenta/entrar/", ok), "/cuenta/estante/")
        self.client.logout()
        for _ in range(20):
            self.client.post("/cuenta/entrar/", {**ok, "password": "mal"})
        self.assertContains(self.client.post("/cuenta/entrar/", ok), "Demasiados intentos")

    def test_recuperar_ignora_host_falso(self):
        self.client.post("/cuenta/recuperar/", {"email": "ana@example.com"}, headers={"host": "malo.example"})
        self.assertIn("http://localhost:8000/cuenta/recuperar/", mail.outbox[0].body)

    def test_borrar_cuenta(self):
        Entrada.objects.create(usuario=self.ana, novela=self.n, nota=5)
        self.client.force_login(self.ana)
        self.client.post("/cuenta/borrar/", {"clave": "mal"})
        self.assertTrue(Usuario.objects.filter(username="ana").exists())
        self.client.post("/cuenta/borrar/", {"clave": "clave-larga-1"})
        self.assertFalse(Usuario.objects.filter(username="ana").exists())
        self.n.refresh_from_db()
        self.assertEqual((self.n.lectores, self.n.nota_media), (0, 0))


class Publicidad(Base):
    def setUp(self):
        super().setUp()
        self.ad = Anuncio.objects.create(nombre="x", espacio="cabecera", codigo="<b>COMPRA</b>")

    def test_se_muestra_salvo_donantes_y_adultos(self):
        self.assertContains(self.client.get("/"), "<b>COMPRA</b>")
        self.ana.sin_anuncios = True
        self.ana.save()
        self.client.force_login(self.ana)
        self.assertNotContains(self.client.get("/"), "COMPRA")
        self.client.logout()
        self.n.adulta = True
        self.n.save()
        self.client.post(self.n.get_absolute_url())
        self.assertNotContains(self.client.get(self.n.get_absolute_url()), "COMPRA")

    def test_caducado(self):
        self.ad.hasta = timezone.now() - timedelta(minutes=1)
        self.ad.save()
        self.assertNotContains(self.client.get("/"), "COMPRA")

    def test_ads_txt(self):
        self.assertEqual(self.client.get("/ads.txt").status_code, 404)
        with override_settings(ADS_TXT="google.com, pub-1, DIRECT, f0"):
            self.assertContains(self.client.get("/ads.txt"), "pub-1")

    def test_personal_sin_superusuario_no_toca_codigo(self):
        self.beto.is_staff = True
        self.beto.save()
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(reverse("admin:anuncios_anuncio_changelist")).status_code, 403)


class Personalizar(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.ana)

    def codigos(self):
        return [l.codigo for l in self.client.get("/").context["pagina"]]

    def test_filtros_de_novedades(self):
        g = Genero.objects.get(slug="horror")
        self.n.generos.add(g)
        Lanzamiento.objects.create(novela=self.n, capitulo=9, url="https://example.com/9")  # sin grupo
        self.assertEqual(len(self.codigos()), 4)
        self.client.post("/cuenta/filtros/", {"ocultar_grupos": [self.grupo.pk]})
        self.assertEqual(self.codigos(), ["c9"])
        self.client.post("/cuenta/filtros/", {"ocultar_generos": [g.pk]})
        self.assertEqual(self.codigos(), [])
        self.client.post("/cuenta/filtros/", {"ocultar_origenes": ["zh"]})
        self.assertEqual(self.codigos(), [])
        self.client.post("/cuenta/filtros/", {})
        self.assertEqual(len(self.codigos()), 4)
        self.client.post(reverse("ocultar_novela", args=[self.n.slug]))
        self.assertEqual(self.codigos(), [])
        self.assertContains(self.client.get("/explorar/"), "Corazón de sal")

    def test_ocultar_leidos_y_marcas(self):
        self.estante(capitulo="2")
        r = self.client.get("/")
        self.assertContains(r, "con-boton leido", 2)
        self.assertContains(r, "con-boton pendiente", 1)
        self.client.post("/cuenta/filtros/", {"ocultar_leidos": "on"})
        self.assertEqual(self.codigos(), ["c3"])

    def test_seguir_grupo_avisa_una_vez(self):
        vieja = Notificacion.objects.count()
        self.client.post(reverse("seguir_grupo", args=[self.grupo.slug]))
        self.caps[0].save()  # la novela ya la traducía antes de seguirlo
        self.assertEqual(Notificacion.objects.count(), vieja)
        otra = Novela.objects.create(titulo="Otra", sinopsis="x")
        for c in (1, 2):
            Lanzamiento.objects.create(novela=otra, grupo=self.grupo, capitulo=c, url="https://example.com/")
        self.assertIn("Linterna empezó a traducir", self.ana.notificaciones.get().texto)
        self.assertEqual(self.client.get("/").context["sin_leer"], 1)
        self.assertContains(self.client.get("/cuenta/avisos/"), 'class="nuevo"')
        self.assertEqual(self.client.get("/").context["sin_leer"], 0)

    def test_seguir_autor_y_adultas(self):
        p = Persona.objects.create(nombre="Bai")
        self.client.post(reverse("seguir_autor", args=[p.slug]))
        for adulta, total in ((True, 0), (False, 1)):
            n = Novela.objects.create(titulo=f"N {adulta}", sinopsis="x", adulta=adulta)
            n.autores.add(p)
            n.save()
            self.assertEqual(self.ana.notificaciones.count(), total)
        self.client.post(reverse("seguir_autor", args=[p.slug]))
        self.assertFalse(self.ana.seguimientos.exists())

    def test_avisa_del_envio(self):
        l = Lanzamiento.objects.create(novela=self.n, capitulo=8, url="https://example.com/",
                                       revision="pendiente", enviado_por=self.ana)
        self.assertFalse(self.ana.notificaciones.exists())
        l.revision = "rechazado"
        l.save()
        l.save()
        self.assertIn("no se ha aceptado", self.ana.notificaciones.get().texto)

    def test_lote_solo_lo_propio(self):
        self.estante(capitulo="1", nota="4")
        ajena = Entrada.objects.create(usuario=self.beto, novela=self.n)
        mia = self.ana.entradas.get()
        url = reverse("estante_lote")
        self.client.post(url, {"e": [mia.pk, ajena.pk, "x"], "accion": "terminada"})
        ajena.refresh_from_db(), mia.refresh_from_db()
        self.assertEqual((mia.estado, ajena.estado), ("terminada", "leyendo"))
        self.client.post(url, {"e": [mia.pk, ajena.pk], "accion": "quitar"})
        self.assertEqual(list(Entrada.objects.all()), [ajena])
        self.n.refresh_from_db()
        self.assertEqual((self.n.lectores, self.n.notas), (1, 0))

    def test_apuntes_privados_buscar_y_exportar(self):
        self.estante(capitulo="1")
        e = self.ana.entradas.get()
        url = reverse("apuntes", args=[e.pk])
        self.client.post(url, {"etiquetas": "té verde, favorita", "apuntes": "=secreto()"})
        t = "/cuenta/estante/?estado=todo&"
        for q, hay in (("q=corazon", 1), ("q=secreto", 1), ("etiqueta=favorita", 1), ("etiqueta=té", 0), ("genero=horror", 0)):
            self.assertEqual(len(self.client.get(t + q).context["pagina"]), hay, q)
        self.assertIn("'=secreto()", self.client.get("/cuenta/estante/exportar/").content.decode())
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(url).status_code, 404)
        for pagina in (self.ana.get_absolute_url(), self.n.get_absolute_url()):
            self.assertNotContains(self.client.get(pagina), "secreto")

    def test_historial(self):
        self.estante(capitulo="2")
        self.estante(capitulo="2")
        self.estante(capitulo="3")
        self.assertEqual([(h.desde, h.hasta) for h in Historial.objects.all()], [(2, 3), (0, 2)])


RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>Blog</title>
<item><title>Corazón de Sal – Vol. 2 Capítulo 15: El faro</title><link>https://g.example.com/15</link>
<pubDate>{hoy}</pubDate></item>
<item><title>Heart of Salt Chapter 14.5</title><link>https://g.example.com/14-5</link>
<pubDate>Mon, 06 Jan 2020 10:00:00 +0000</pubDate></item>
<item><title>Estamos de vacaciones</title><link>https://g.example.com/v</link></item>
<item><title>Corazón de sal 16</title><link>javascript:alert(1)</link></item></channel></rss>"""
ATOM = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Corazon de sal c20</title>
<link rel="edit" href="/x"/><link href="/20"/><updated>2024-01-02T03:04:05Z</updated></entry></feed>"""


class Feeds(Base):
    def setUp(self):
        super().setUp()
        self.n.otros_titulos = "Heart of Salt"
        self.n.save()
        self.grupo.feed = "https://g.example.com/feed/"
        self.grupo.save()

    def traer(self, xml):
        return feeds.traer(self.grupo, feeds.indice_titulos(), xml.encode())

    def test_rss(self):
        rss = RSS.replace("{hoy}", timezone.now().strftime("%a, %d %b %Y %H:%M:%S +0000"))
        self.assertEqual(self.traer(rss), (2, ["Estamos de vacaciones"]))
        a, b = Lanzamiento.objects.get(capitulo=15), Lanzamiento.objects.get(capitulo="14.5")
        self.assertEqual((a.volumen, a.revision, a.en_novedades, b.en_novedades), (2, "pendiente", True, False))
        a.revision = "rechazado"
        a.save()
        self.assertEqual(self.traer(rss)[0], 0)

    def test_atom_directo(self):
        self.grupo.feed_directo = True
        self.assertEqual(self.traer(ATOM), (1, []))
        l = Lanzamiento.objects.get(capitulo=20)
        self.assertEqual((l.url, l.revision), ("https://g.example.com/20", "publicado"))

    def test_reconocer(self):
        Novela.objects.create(titulo="Corazón", sinopsis="x")
        Novela.objects.create(titulo="Nivel 99", sinopsis="x")
        i = feeds.indice_titulos()
        for titulo, espera in (
            ("Corazón de sal Cap. 7", (self.n.pk, None, 7)), ("[Corazón de sal] v3c12", (self.n.pk, 3, 12)),
            ("Nivel 99 – Capítulo 4", (Novela.objects.get(titulo="Nivel 99").pk, None, 4)),
            ("Corazón de sal: reseña de 2 tomos y 3 extras", None), ("Corazón de sal", None),
            ("Descorazonado cap 3", None)):
            self.assertEqual(feeds.reconocer(titulo, i), espera, titulo)

    def test_no_entra_en_la_red_interna(self):
        for url in ("http://127.0.0.1/", "http://169.254.169.254/latest", "http://[::1]/", "file:///etc/passwd"):
            with self.assertRaises(ValueError):
                feeds.descargar(url)

    def test_feed_roto_no_para_a_los_demas(self):
        otro = Grupo.objects.create(nombre="Zeta", feed="https://z.example.com/")
        with mock.patch.object(feeds, "descargar", side_effect=[b"<roto", ATOM.encode()]):
            feeds.traer_todos()
        self.grupo.refresh_from_db()
        self.assertIn("No se pudo leer", self.grupo.feed_estado)
        self.assertEqual(otro.lanzamientos.count(), 1)


class Panel(Base):
    def test_solo_equipo(self):
        self.assertEqual(self.client.get("/panel/").status_code, 302)
        for u, codigo in ((self.ana, 403), (self.jefa, 200)):
            self.client.force_login(u)
            self.assertEqual(self.client.get("/panel/").status_code, codigo)
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post("/panel/revisar/novela/", {"id": 1}).status_code, 403)

    def test_revisar(self):
        ls = [Lanzamiento.objects.create(novela=self.n, capitulo=c, url="https://example.com/",
                                         revision="pendiente", enviado_por=self.ana) for c in (8, 9)]
        a = Aviso.objects.create(motivo="otro", mensaje="hola <b>")
        self.client.force_login(self.jefa)
        self.assertContains(self.client.get("/panel/"), "hola &lt;b&gt;")
        self.client.post("/panel/revisar/capitulo/", {"id": [x.pk for x in ls], "accion": "publicado"})
        self.client.post("/panel/revisar/aviso/", {"id": a.pk})
        self.n.refresh_from_db(), a.refresh_from_db()
        self.assertEqual((self.n.ultimo_capitulo, a.resuelto, self.ana.notificaciones.count()), (9, True, 2))

    def test_busquedas_sin_resultado(self):
        nav = {"headers": {"user-agent": "Firefox"}}
        for q in ("Dragón azul", "dragon  AZUL", "corazon"):
            self.client.get("/explorar/", {"q": q}, **nav)
        self.client.get("/explorar/", {"q": "corazon de sal", "g": "horror"}, **nav)
        self.client_class().get("/explorar/", {"q": "dragón azul"}, **nav)
        b = BusquedaFallida.objects.get()
        self.assertEqual((b.texto, b.veces), ("dragon azul", 2))

    def test_datos_para_buscadores(self):
        self.n.sinopsis = "</script><script>alert(1)</script>"
        self.n.save()
        html = self.client.get(self.n.get_absolute_url()).content.decode()
        self.assertNotIn("<script>alert(1)", html)
        d = json.loads(html.split('ld+json">')[1].split("</script>")[0])
        self.assertEqual((d["name"], d["description"]), ("Corazón de sal", self.n.sinopsis))


class Importar(Base):
    def test_lista_pegada(self):
        self.n.otros_titulos = "Heart of Salt"
        self.n.save()
        Novela.objects.create(titulo="Nivel 99", sinopsis="x")
        self.client.force_login(self.ana)
        r = self.client.post("/cuenta/estante/importar/", {
            "texto": "heart of salt, 2\nNivel 99\nNo existe, la verdad - cap 7\n\n"},
            headers={"user-agent": "Firefox"})
        self.assertEqual((r.context["hechas"], r.context["perdidas"]), (2, ["No existe, la verdad"]))
        self.assertEqual({e.novela.titulo: e.capitulo for e in self.ana.entradas.all()},
                         {"Corazón de sal": 2, "Nivel 99": 0})
        self.assertEqual(BusquedaFallida.objects.get().texto, "no existe, la verdad")
        self.client.post("/cuenta/estante/importar/", {"texto": "Corazón de sal 1"})
        self.assertEqual(self.ana.entradas.get(novela=self.n).capitulo, 2)

    def test_ida_y_vuelta(self):
        Entrada.objects.create(usuario=self.ana, novela=self.n, capitulo="2.5", nota=4, estado="pausa",
                               etiquetas="té", apuntes="=ojo,\nseguir")
        self.client.force_login(self.ana)
        datos = self.client.get("/cuenta/estante/exportar/").content
        self.client.force_login(self.beto)
        self.client.post("/cuenta/estante/importar/", {"archivo": SimpleUploadedFile("a.csv", datos)})
        e = self.beto.entradas.get()
        self.assertEqual((float(e.capitulo), e.nota, e.estado, e.etiquetas, e.apuntes),
                         (2.5, 4, "pausa", "té", "=ojo,\nseguir"))

    def test_novelas(self):
        self.client.force_login(self.jefa)
        plantilla = self.client.get("/panel/importar/plantilla.csv").content.decode("utf-8-sig")
        filas = (plantilla + "Mala,,Uno,Texto,,,,,,,,Inventado,\n" + "Sin sinopsis,,Uno,,,,,,,,,Horror,\n"
                 + "Corazón de sal,,Uno,Texto,,,,,,,,Horror,\n")
        subir = lambda b: self.client.post("/panel/importar/", {"archivo": SimpleUploadedFile("n.csv", b)})
        r = subir(filas.encode())
        self.assertEqual((r.context["creadas"], [e[0] for e in r.context["errores"]]), (1, [3, 4, 5]))
        n = Novela.objects.get(titulo="Título de ejemplo")
        self.assertEqual((n.origen, n.tipo, n.anio, n.lista_otros_titulos, n.generos.count()),
                         ("zh", "web", 2021, ["Example Title", "Otro nombre"], 2))
        excel = "titulo;autores;sinopsis;generos\nÑandú;José;Corre.;Acción\n".encode("cp1252")
        self.assertEqual(subir(excel).context["creadas"], 1)
        self.client.force_login(self.ana)
        self.assertEqual(subir(excel).status_code, 403)

    def test_portada_gigante(self):
        from PIL import Image
        b = io.BytesIO()
        Image.new("1", (9000, 9000)).save(b, "PNG")
        self.client.force_login(self.ana)
        r = self.client.post(reverse("proponer_novela"), {
            "titulo": "G", "portada": SimpleUploadedFile("g.png", b.getvalue(), "image/png")})
        self.assertContains(r, "demasiados píxeles")


@override_settings(VERIFICAR_CORREO=True)
class Correo(Base):
    def test_confirmar(self):
        self.client.post("/cuenta/registro/", {
            "username": "nuevo", "email": "n@example.com", "password1": "Zanahoria-77", "password2": "Zanahoria-77"})
        enlace = next(l for l in mail.outbox[0].body.splitlines() if l.startswith("http"))
        ruta = enlace.replace("http://localhost:8000", "")
        self.assertRedirects(self.client.get("/listas/nueva/"), "/cuenta/ajustes/")
        self.assertEqual(self.estante(capitulo="1").status_code, 302)  # el estante sí funciona
        self.client.get(ruta[:-3] + "xx/")
        self.assertEqual(self.client.get("/listas/nueva/").status_code, 302)
        self.client.get(ruta)
        self.assertEqual(self.client.get("/listas/nueva/").status_code, 200)
        self.client.post("/cuenta/ajustes/", {"email": "otro@example.com"})
        self.assertEqual(len(mail.outbox), 2)
        self.client.get(ruta)  # el enlace del correo anterior ya no vale
        self.assertFalse(Usuario.objects.get(username="nuevo").correo_verificado)

    def test_correo_caido_no_impide_registrarse(self):
        with mock.patch("cuentas.correo.send_mail", side_effect=OSError), self.assertLogs("cuentas.correo"):
            self.client.post("/cuenta/registro/", {"username": "nuevo", "email": "n@example.com",
                                                   "password1": "Zanahoria-77", "password2": "Zanahoria-77"})
        self.assertTrue(Usuario.objects.filter(username="nuevo").exists())


@override_settings(CLAVE_PRIVADA="abre-te")
class Privado(Base):
    def test_solo_con_clave(self):
        r = self.client.get("/novela/corazon-de-sal/?grupo=x")
        self.assertRedirects(r, "/acceso/?a=%2Fnovela%2Fcorazon-de-sal%2F%3Fgrupo%3Dx")
        self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow")
        self.assertRedirects(self.client.get("/trastienda/"), "/acceso/?a=%2Ftrastienda%2F")
        self.assertContains(self.client.get("/robots.txt"), "Disallow: /\n")
        self.assertEqual(self.client.get("/salud/").status_code, 200)
        self.assertNotContains(self.client.get("/acceso/"), "Corazón")
        self.assertContains(self.client.post("/acceso/", {"clave": "mala"}), "Esa no es la clave")
        self.assertRedirects(self.client.post("/acceso/?a=/generos/", {"clave": " abre-te "}), "/generos/")
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertRedirects(self.client.post("/acceso/?a=//malo.com", {"clave": "abre-te"}), "/")
        self.client.force_login(self.ana)  # iniciar sesión no pide la clave otra vez
        self.assertEqual(self.client.get("/").status_code, 200)
        with override_settings(CLAVE_PRIVADA="otra"):
            self.assertEqual(self.client.get("/").status_code, 302)

    def test_limite(self):
        for _ in range(15):
            self.client.post("/acceso/", {"clave": "mala"})
        self.assertContains(self.client.post("/acceso/", {"clave": "abre-te"}), "Demasiados")


class Entrar(Base):
    def entra(self, quien, clave="clave-larga-1"):
        self.client.logout()
        self.client.post("/cuenta/entrar/", {"username": quien, "password": clave})
        return self.client.session.get("_auth_user_id")

    def test_usuario_o_correo(self):
        for quien in ("ana", "Ana", "ana@example.com", "ANA@example.com"):
            self.assertEqual(self.entra(quien), str(self.ana.pk), quien)
        self.assertIsNone(self.entra("ana@example.com", "otra"))
        self.assertIsNone(self.entra("nadie@example.com"))
        Usuario.objects.filter(pk=self.ana.pk).update(is_active=False)
        self.assertIsNone(self.entra("ana@example.com"))

    def test_usuario_sin_arroba(self):
        r = self.client.post("/cuenta/registro/", {"username": "beto@example.com", "email": "z@example.com",
                                                   "password1": "Zanahoria-77", "password2": "Zanahoria-77"})
        self.assertContains(r, "no puede llevar @")


class Descubrir(Base):
    def test_para_ti(self):
        a, b = Genero.objects.all()[:2]
        self.n.generos.add(a)
        si = Novela.objects.create(titulo="Afín", sinopsis="x")
        si.generos.add(a)
        no = Novela.objects.create(titulo="Ajena", sinopsis="x")
        no.generos.add(b)
        adulta = Novela.objects.create(titulo="Adulta", sinopsis="x", adulta=True)
        adulta.generos.add(a)
        self.assertEqual(servicios.para_ti(self.ana), ([], []))
        e = Entrada.objects.create(usuario=self.ana, novela=self.n, nota=5)
        self.assertEqual(servicios.para_ti(self.ana), ([si], [a.nombre.lower()]))
        self.ana.ocultar_novelas.add(si)
        self.assertEqual(servicios.para_ti(self.ana)[0], [])
        e.nota = 1
        e.save()
        self.assertEqual(servicios.para_ti(self.ana), ([], []))

    def test_tambien_leen(self):
        otra = Novela.objects.create(titulo="Compañera", sinopsis="x")
        for i, u in enumerate((self.ana, self.beto, self.jefa)):
            self.assertEqual(list(servicios.tambien_leen(self.n, self.ana)), [])
            for n in (self.n, otra):
                Entrada.objects.create(usuario=u, novela=n)
        self.assertEqual(list(servicios.tambien_leen(self.n, self.ana)), [otra])
        self.assertContains(self.client.get(self.n.get_absolute_url()), "Quien la lee también lee")

    def test_resumen(self):
        self.client.force_login(self.ana)
        self.estante(capitulo="50")  # por donde iba al añadirla: no es lectura de hoy
        self.estante(capitulo="53")
        self.estante(capitulo="51")  # corregir hacia atrás no resta ni suma
        r = self.client.get("/cuenta/resumen/?anio=abc")
        self.assertEqual((r.context["total"], r.context["novelas"], r.context["dias"]), (3, 1, 1))


class Enlaces(Base):
    def test_se_confirma_antes_de_avisar(self):
        with mock.patch("catalogo.enlaces.existe", side_effect=lambda u: not u.endswith("/2")):
            self.assertEqual(enlaces.comprobar(), 3)
            self.assertEqual(enlaces.comprobar(), 0)  # recién mirados
            Lanzamiento.objects.update(comprobado=timezone.now() - timedelta(days=2))
            self.assertEqual(enlaces.comprobar(), 1)  # solo repite el dudoso
        self.client.force_login(self.jefa)
        r = self.client.get("/panel/")
        self.assertEqual([l.capitulo for l in r.context["caidos"]], [2])
        self.client.post("/panel/revisar/capitulo/", {"id": self.caps[1].pk, "accion": "retirar"})
        self.n.refresh_from_db()
        self.assertEqual(self.n.num_lanzamientos, 2)
        self.assertEqual(len(self.client.get("/panel/").context["caidos"]), 0)

    def test_por_web_y_dudas(self):
        with mock.patch("catalogo.enlaces.existe", return_value=True):
            self.assertEqual(enlaces.comprobar(por_web=2), 2)
        self.assertTrue(enlaces.existe("http://127.0.0.1/x"))  # no se mira la red interna


class Grupos(Base):
    """Cuentas de grupo: quién entra, qué puede publicar y qué no puede saltarse."""

    def setUp(self):
        super().setUp()
        self.grupo.web = "https://www.linterna.net/"
        self.grupo.save()
        self.base = f"/grupo/{self.grupo.slug}/"
        self.g = self.base + "gestionar/"

    def dar(self, usuario=None, responsable=True):
        m = Miembro.objects.create(grupo=self.grupo, usuario=usuario or self.ana, responsable=responsable)
        self.client.force_login(m.usuario)
        return m

    def capitulo(self, url, n="9", **mas):
        self.client.post(reverse("proponer_capitulo", args=[self.n.slug]),
                         {"grupo": self.grupo.pk, "capitulo": n, "url": url, **mas})
        return Lanzamiento.objects.filter(capitulo=n).order_by("-pk").first()

    def test_que_enlaces_son_suyos(self):
        for url, suyo in (
            ("https://linterna.net/c1", True), ("http://www.linterna.net/c1", True),
            ("https://blog.linterna.net/c1", True), ("https://LINTERNA.net:443/x", True),
            ("https://linterna.net.malo.com/", False), ("https://malolinterna.net/", False),
            ("https://linterna.net@malo.com/", False), ("https://malo.com\\@linterna.net/", False),
            ("https://malo.com/?linterna.net", False), ("https://[roto", False), ("", False)):
            self.assertEqual(self.grupo.es_suyo(url), suyo, url)
        self.assertFalse(Grupo(nombre="Sin web").es_suyo("https://cualquiera.com/"))

    def test_pedir_y_recibir_la_cuenta(self):
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(self.g).status_code, 404)
        self.assertContains(self.client.get(self.base), "Este es mi grupo")
        with mock.patch.object(feeds, "descargar", return_value=b"<p>nada</p>"):
            self.assertContains(self.client.post(self.base + "es-mio/", {"prueba": ""}), "Pon el código en tu web")
            self.assertFalse(SolicitudGrupo.objects.exists())
            self.client.post(self.base + "es-mio/", {"prueba": "Soy Ana en el Discord"})
        s = SolicitudGrupo.objects.get()
        self.assertIsNone(s.codigo_visto)
        with mock.patch.object(feeds, "descargar", return_value=f"<p>{s.codigo}</p>".encode()):
            self.client.post(self.base + "es-mio/", {"prueba": "Soy Ana"})
        s.refresh_from_db()
        self.assertIsNotNone(s.codigo_visto)
        self.assertEqual(self.client.get(self.g).status_code, 404)  # el código solo no da acceso
        self.assertEqual(self.client.post(f"/panel/solicitud/{s.pk}/", {"accion": "aceptar"}).status_code, 403)
        otra = SolicitudGrupo(grupo=self.grupo, usuario=self.beto)
        self.assertNotEqual(otra.codigo, s.codigo)

        self.client.force_login(self.jefa)
        self.assertContains(self.client.get("/panel/"), "Su código está en la web")
        self.client.post(f"/panel/solicitud/{s.pk}/", {"accion": "aceptar"})
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(self.g).status_code, 200)
        self.assertIn("Ya puedes llevar", self.ana.notificaciones.get().texto)
        self.assertContains(self.client.get("/"), self.g)
        self.client.force_login(self.beto)  # ya tiene quien lo lleve
        self.client.post(self.base + "es-mio/", {"prueba": "yo"})
        self.assertEqual(SolicitudGrupo.objects.count(), 1)
        self.assertContains(self.client.get(self.base + "es-mio/"), "Pídele que te añada")

    def test_grupo_nuevo_con_cuenta(self):
        self.client.force_login(self.ana)
        d = {"nombre": "Faro", "web": "https://faro.org", "soy": "on", "prueba": "x"}
        self.assertContains(self.client.post("/enviar/grupo/", {**d, "web": ""}), "Hace falta")
        self.assertContains(self.client.post("/enviar/grupo/", {**d, "prueba": ""}), "Cuéntanos cómo")
        self.assertContains(self.client.post("/enviar/grupo/", {**d, "web": "http://linterna.net"}),
                            "Esa web ya es la de Linterna")
        self.client.post("/enviar/grupo/", d)
        s = SolicitudGrupo.objects.get()
        self.assertEqual((s.usuario, s.grupo.revision), (self.ana, "pendiente"))
        self.client.force_login(self.jefa)
        self.client.post(f"/panel/solicitud/{s.pk}/", {"accion": "aceptar"})
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get("/grupo/faro/gestionar/").status_code, 200)

    def test_rechazar_el_grupo_cierra_la_peticion(self):
        g = Grupo.objects.create(nombre="Falso", revision="pendiente")
        s = SolicitudGrupo.objects.create(grupo=g, usuario=self.ana)
        g.revision = "rechazado"
        g.save()
        s.refresh_from_db()
        self.assertEqual(s.estado, "rechazada")

    def test_publica_directo_solo_a_su_web(self):
        self.dar(responsable=False)
        r = self.client.get(reverse("proponer_capitulo", args=[self.n.slug]))
        self.assertEqual((r.context["form"].initial["grupo"], r.context["form"].initial["capitulo"]),
                         (self.grupo, 4))
        self.assertEqual(self.capitulo("https://linterna.net/9").revision, "publicado")
        self.assertFalse(self.ana.notificaciones.exists())  # publicar lo propio no necesita aviso
        self.assertEqual(self.capitulo("https://malo.com/10", "10").revision, "pendiente")
        otro = Grupo.objects.create(nombre="Otro", web="https://linterna.net/otro")
        self.assertEqual(self.capitulo("https://linterna.net/11", "11", grupo=otro.pk).revision, "pendiente")
        self.client.force_login(self.beto)
        self.assertEqual(self.capitulo("https://linterna.net/12", "12").revision, "pendiente")

    def test_en_bloque_solo_a_su_web(self):
        self.dar()
        r = reverse("proponer_capitulo", args=[self.n.slug])
        d = {"grupo": self.grupo.pk, "capitulo": "20", "hasta": "40"}
        self.assertContains(self.client.post(r, {**d, "url": "https://malo.com/{n}"}), "Varios de golpe")
        self.client.post(r, {**d, "url": "https://{n}.malo.com/"})
        self.assertFalse(Lanzamiento.objects.filter(capitulo__gte=20).exists())
        Lanzamiento.objects.create(novela=self.n, grupo=self.grupo, capitulo=30, revision="rechazado",
                                   url="https://linterna.net/30")
        self.client.post(r, {**d, "url": "https://linterna.net/{n}"})
        nuevos = Lanzamiento.objects.filter(capitulo__gte=20, revision="publicado")
        self.assertEqual((nuevos.count(), nuevos.filter(capitulo=30).exists()), (20, False))

    def test_lo_que_retira_el_equipo_no_vuelve(self):
        self.dar()
        lan = self.capitulo("https://linterna.net/9")

        def ir(accion):
            self.client.post(self.g + "revisar/", {"id": lan.pk, "accion": accion})

        ir("retirar")
        lan.refresh_from_db()
        self.assertEqual(lan.revision, "rechazado")
        self.assertContains(self.client.get(self.g + "capitulos/?ver=retirados"), "linterna.net/9")
        ir("recuperar")
        lan.refresh_from_db()
        self.assertEqual((lan.revision, lan.retirado_grupo), ("publicado", False))
        self.client.force_login(self.jefa)
        self.client.post("/panel/revisar/capitulo/", {"id": lan.pk, "accion": "retirar"})
        self.client.force_login(self.ana)
        ir("recuperar")
        ir("publicar")
        lan.refresh_from_db()
        self.assertEqual(lan.revision, "rechazado")
        self.assertNotContains(self.client.get(self.g + "capitulos/?ver=retirados"), "linterna.net/9")
        self.assertEqual(self.client.get(f"{self.g}capitulos/{lan.pk}/").status_code, 404)
        for url in ("https://linterna.net/9", "https://linterna.net/9?otra"):  # ni cambiando el enlace
            lan = self.capitulo(url)
            self.assertEqual(lan.revision, "pendiente")
            ir("publicar")  # ni confirmándoselo él mismo
            lan.refresh_from_db()
            self.assertEqual(lan.revision, "pendiente")
            self.assertEqual(self.client.get(self.g).context["ajenos"], [lan])
            lan.delete()
        self.grupo.feed, self.grupo.feed_directo = "https://linterna.net/feed/", True
        feeds.traer(self.grupo, feeds.indice_titulos(),
                    ATOM.replace("c20", "c9").replace('"/20"', '"/9-bis"').encode())
        self.assertEqual(Lanzamiento.objects.get(url__contains="9-bis").revision, "pendiente")

    def test_enlace_caido_se_puede_reponer(self):
        self.dar()
        lan = self.capitulo("https://linterna.net/9")
        Lanzamiento.objects.filter(pk=lan.pk).update(fallos=3, revision="rechazado")
        self.assertEqual(self.capitulo("https://linterna.net/nueve").revision, "publicado")

    def test_solo_toca_lo_suyo(self):
        self.dar()
        otro = Grupo.objects.create(nombre="Otro", web="https://otro.com")
        ajeno = Lanzamiento.objects.create(novela=self.n, grupo=otro, capitulo=50, url="https://otro.com/1")
        self.client.post(self.g + "revisar/", {"id": ajeno.pk, "accion": "retirar"})
        ajeno.refresh_from_db()
        self.assertEqual(ajeno.revision, "publicado")
        self.assertEqual(self.client.get(f"{self.g}capitulos/{ajeno.pk}/").status_code, 404)
        self.assertEqual(self.client.get("/grupo/otro/gestionar/").status_code, 404)

    def test_corregir_un_capitulo(self):
        self.dar(responsable=False)
        lan = self.capitulo("https://linterna.net/9")
        Lanzamiento.objects.filter(pk=lan.pk).update(fallos=3)
        r = f"{self.g}capitulos/{lan.pk}/"
        self.assertContains(self.client.post(r, {"capitulo": "9", "url": "https://malo.com/"}), "enlace a la web")
        self.client.post(self.g + "revisar/", {"id": lan.pk, "accion": "funciona"})
        self.client.post(r, {"capitulo": "9.5", "url": "https://linterna.net/9b"})
        lan.refresh_from_db()
        self.assertEqual((float(lan.capitulo), lan.url, lan.fallos), (9.5, "https://linterna.net/9b", 0))

    def test_confirma_lo_que_mandan_los_lectores(self):
        self.client.force_login(self.beto)
        bueno, ajeno = self.capitulo("https://linterna.net/9"), self.capitulo("https://malo.com/10", "10")
        self.assertEqual(servicios.capitulos_para_equipo().count(), 2)  # aún nadie lleva el grupo
        self.dar()
        self.assertEqual(servicios.capitulos_para_equipo().count(), 0)
        r = self.client.get(self.g)
        self.assertEqual((r.context["por_confirmar"], r.context["ajenos"]), ([bueno], [ajeno]))
        self.client.post(self.g + "revisar/", {"id": [bueno.pk, ajeno.pk], "accion": "publicar"})
        bueno.refresh_from_db(), ajeno.refresh_from_db()
        self.assertEqual((bueno.revision, ajeno.revision), ("publicado", "pendiente"))
        self.assertIn("ya está publicado", self.beto.notificaciones.get().texto)
        Lanzamiento.objects.filter(pk=ajeno.pk).update(creado=timezone.now() - timedelta(days=4))
        self.assertEqual(servicios.capitulos_para_equipo().get(), ajeno)  # el grupo no lo resolvió
        self.assertEqual(self.capitulo("https://malo.com/11", "11").revision, "pendiente")
        self.assertEqual(servicios.capitulos_para_equipo().count(), 2)  # el suyo a otra web, enseguida

    def test_solo_el_grupo(self):
        Grupo.objects.update(solo_miembros=True)
        self.client.force_login(self.beto)
        self.assertIsNone(self.capitulo("https://linterna.net/9"))
        self.dar()
        self.assertEqual(self.capitulo("https://linterna.net/9").revision, "publicado")

    def test_novela_en_revision(self):
        self.dar()
        Seguimiento.objects.create(usuario=self.beto, grupo=self.grupo)
        self.n = Novela.objects.create(titulo="Estreno", sinopsis="x", revision="pendiente", enviado_por=self.ana)
        lan = self.capitulo("https://linterna.net/9")
        Lanzamiento.objects.filter(pk=lan.pk).update(fecha=timezone.now() - timedelta(days=5))
        self.assertContains(self.client.get(self.g), "la ficha espera revisión")
        self.assertNotContains(self.client_class().get("/"), "Estreno")
        self.assertEqual(self.client_class().get(f"/ir/{lan.pk}/").status_code, 404)
        self.assertFalse(self.beto.notificaciones.exists())
        self.client.force_login(self.jefa)
        self.client.post("/panel/revisar/novela/", {"id": self.n.pk, "accion": "publicado"})
        self.assertEqual(self.client_class().get("/").context["pagina"][0], lan)  # estrena hoy
        self.assertIn("empezó a traducir", self.beto.notificaciones.get().texto)
        suelta = Novela.objects.create(titulo="Ajena", sinopsis="x", revision="pendiente", enviado_por=self.beto)
        self.client.force_login(self.beto)  # lector sin grupo: espera
        self.assertEqual(self.client.get(reverse("proponer_capitulo", args=[suelta.slug])).status_code, 404)

    def test_miembros(self):
        yo = self.dar()
        self.assertContains(self.client.post(self.g + "miembros/nuevo/", {"usuario": "nadie"}, follow=True), "No hay ningún")
        self.client.post(self.g + "miembros/nuevo/", {"usuario": "BETO"})
        beto = Miembro.objects.get(usuario=self.beto)
        self.assertFalse(beto.responsable)
        self.assertIn("te ha añadido", self.beto.notificaciones.get().texto)

        def ruta(m):
            return f"{self.g}miembros/{m.pk}/"

        for accion in ("quitar", "normal"):  # no puede dejar el grupo sin responsable
            self.client.post(ruta(yo), {"accion": accion})
        self.assertTrue(Miembro.objects.get(pk=yo.pk).responsable)
        self.client.force_login(self.beto)
        for r in ("ajustes/", "miembros/nuevo/", "feed/buscar/"):
            self.assertEqual(self.client.post(self.g + r).status_code, 404, r)
        self.assertEqual(self.client.post(ruta(yo), {"accion": "quitar"}).status_code, 404)
        self.assertEqual(self.client.post(ruta(beto), {"accion": "responsable"}).status_code, 404)
        self.client.post(ruta(beto), {"accion": "quitar"})
        self.assertEqual(self.client.get(self.g).status_code, 404)

    def test_mudanza_de_web(self):
        self.dar()
        Grupo.objects.update(feed="https://linterna.net/feed/")
        a, b = self.capitulo("https://linterna.net/9?x=1"), self.capitulo("https://malo.com/10", "10")
        Lanzamiento.objects.filter(pk=a.pk).update(fallos=2)
        self.client.post(self.g + "ajustes/", {"que": "web", "web_nueva": "https://faro.org/", "web_mudar": "on"})
        self.grupo.refresh_from_db()
        self.assertEqual(self.grupo.web, "https://www.linterna.net/")  # hasta que lo apruebe el equipo
        self.assertEqual(self.capitulo("https://faro.org/11", "11").revision, "pendiente")
        self.client.force_login(self.jefa)
        self.assertContains(self.client.get("/panel/"), "Grupos que cambian de web")
        self.client.post(f"/panel/web/{self.grupo.pk}/", {"accion": "aceptar"})
        for x in (self.grupo, a, b):
            x.refresh_from_db()
        self.assertEqual((self.grupo.web, self.grupo.feed, self.grupo.web_nueva),
                         ("https://faro.org/", "https://faro.org/feed/", ""))
        self.assertEqual((a.url, a.fallos, b.url), ("https://faro.org/9?x=1", 0, "https://malo.com/10"))
        self.client.force_login(self.ana)
        self.assertEqual(self.capitulo("https://faro.org/12", "12").revision, "publicado")

    def test_ajustes_y_feed(self):
        self.dar()
        r = self.g + "ajustes/"
        for campo, malo in (("feed", "https://malo.com/feed"), ("discord", "https://malo.com/x"),
                            ("apoyo", "javascript:alert(1)")):
            self.assertTrue(self.client.post(r, {"que": "ajustes", campo: malo}).context["form"].errors, campo)
        portada = b'<link rel="alternate" type="application/rss+xml" href="/comments/feed"><link rel="alternate" type="application/atom+xml" href="/novedades.xml">'
        atom = ATOM.replace("Corazon de sal", "CDS").encode()
        with mock.patch.object(feeds, "descargar", side_effect=lambda u, *a: {
                "https://www.linterna.net/": portada, "https://www.linterna.net/novedades.xml": atom}[u]):
            self.client.post(self.g + "feed/buscar/")
            self.grupo.refresh_from_db()
            self.assertEqual(self.grupo.feed, "https://www.linterna.net/novedades.xml")
            self.assertIn("Sin reconocer (1)", self.grupo.feed_estado)
            self.client.post(f"{self.g}novela/{self.n.slug}/", {"estado": "activa", "alias": "CDS, Sal"})
            self.client.post(self.g + "feed/leer/")
        lan = Lanzamiento.objects.get(capitulo=20)
        self.assertEqual((lan.novela, lan.revision), (self.n, "pendiente"))
        self.assertContains(self.client.get(self.g), "Capítulos por confirmar")

    def test_feed_directo_no_publica_otras_webs(self):
        self.grupo.feed, self.grupo.feed_directo = "https://linterna.net/feed/", True
        feeds.traer(self.grupo, feeds.indice_titulos(), ATOM.replace('"/20"', '"https://malo.com/20"').encode())
        self.assertEqual(Lanzamiento.objects.get(capitulo=20).revision, "pendiente")

    def test_como_va_la_traduccion(self):
        self.dar()
        r = f"{self.g}novela/{self.n.slug}/"
        for estado, ritmo, completa in (("pausa", "En pausa", False), ("completa", "Completa", True),
                                        ("dejada", "Parada", False), ("activa", "En marcha", False)):
            self.client.post(r, {"estado": estado})
            f = self.client.get(self.n.get_absolute_url())
            self.assertEqual((f.context["ritmo"], f.context["novela"].traduccion_completa), (ritmo, completa))
        Novela.objects.update(traduccion_completa=True)  # lo marcó el equipo
        self.client.post(r, {"estado": "activa", "alias": "sal"})
        self.n.refresh_from_db()
        self.assertTrue(self.n.traduccion_completa)

    def test_cifras(self):
        self.dar()
        for u in (self.client, self.client_class()):
            for c in (self.caps[0], self.caps[0], self.caps[1]):
                u.get(f"/ir/{c.pk}/", headers={"user-agent": "Firefox"})
        self.assertEqual(ClicDia.objects.get().total, 4)
        ClicDia.objects.create(grupo=self.grupo, novela=self.n, dia=timezone.localdate() - timedelta(days=20), total=5)
        r = self.client.get(self.g + "visitas/")
        c = r.context
        self.assertEqual((c["hoy"], c["dias7"], c["dias30"], sum(s[1] for s in c["semanas"])), (4, 4, 9, 9))
        self.assertEqual((c["pagina"][0].clics7, c["pagina"][0].clics30, c["pagina"][0].clics), (4, 9, 4))

    def test_origen_visible_salvo_en_privado(self):
        self.assertEqual(self.client.get("/")["Referrer-Policy"], "strict-origin-when-cross-origin")
        with override_settings(CLAVE_PRIVADA="x"):
            self.assertEqual(self.client.get("/acceso/")["Referrer-Policy"], "same-origin")

    def test_caidos_primero_al_grupo(self):
        Lanzamiento.objects.filter(pk=self.caps[0].pk).update(fallos=2)
        self.assertEqual(servicios.enlaces_caidos().count(), 1)
        self.dar()
        self.assertEqual(servicios.enlaces_caidos().count(), 0)
        self.assertEqual(self.client.get(self.g).context["caidos"][0], self.caps[0])
        Lanzamiento.objects.filter(pk=self.caps[0].pk).update(fallos=3)
        self.assertEqual(servicios.enlaces_caidos().count(), 1)

    def test_todas_las_pantallas(self):
        self.dar()
        Traduccion.objects.create(grupo=self.grupo, novela=self.n, estado="pausa")
        Lanzamiento.objects.filter(pk=self.caps[0].pk).update(fallos=2)
        for r in ("", "capitulos/", f"capitulos/?novela={self.n.slug}&ver=raro&p=9", "visitas/", "miembros/", "ajustes/",
                  f"novela/{self.n.slug}/", f"capitulos/{self.caps[0].pk}/"):
            self.assertEqual(self.client.get(self.g + r).status_code, 200, r)
        self.assertContains(self.client.get(self.base), "En pausa")
        self.assertContains(self.client.get(self.base), "Llevar el grupo")
        self.assertContains(self.client_class().get("/grupos/"), "Verificado")
        for r in ("", "capitulos/", "ajustes/"):
            self.assertEqual(self.client_class().get(self.g + r).status_code, 302, r)
        self.client.force_login(self.jefa)  # el equipo puede ayudar a cualquier grupo
        self.assertEqual(self.client.get(self.g + "ajustes/").status_code, 200)
        for m in ("grupo", "solicitudgrupo", "traduccion"):
            self.assertEqual(self.client.get(f"/trastienda/catalogo/{m}/").status_code, 200)
        self.assertEqual(self.client.get(f"/trastienda/catalogo/grupo/{self.grupo.pk}/change/").status_code, 200)


class Equipo(Base):
    """Moderadores: que puedan ayudar sin poder hacerse con el sitio."""

    def nombrar(self, quien="beto", papel="moderador"):
        return self.client.post("/panel/equipo/nombrar/", {"usuario": quien, "papel": papel}, follow=True)

    def moderador(self):
        self.client.force_login(self.jefa)
        self.nombrar()
        self.beto = Usuario.objects.get(pk=self.beto.pk)
        self.client.force_login(self.beto)

    def test_nombrar_y_quitar(self):
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get("/panel/equipo/").status_code, 403)
        self.client.force_login(self.jefa)
        self.assertContains(self.nombrar("nadie"), "No hay ninguna cuenta activa")
        self.assertContains(self.nombrar("BETO"), "beto ya puede entrar en el panel")
        self.assertIn("Ya eres del equipo", self.beto.notificaciones.get().texto)
        self.client.force_login(self.beto)
        for r in ("/panel/", "/panel/equipo/", "/panel/importar/", "/trastienda/", "/trastienda/catalogo/novela/",
                  f"/trastienda/catalogo/novela/{self.n.pk}/change/", f"/trastienda/catalogo/grupo/{self.grupo.pk}/change/",
                  "/trastienda/catalogo/resena/", "/trastienda/catalogo/aviso/", f"/grupo/{self.grupo.slug}/gestionar/"):
            self.assertEqual(self.client.get(r).status_code, 200, r)
        self.client.force_login(self.jefa)
        self.client.post(f"/panel/equipo/{self.beto.pk}/quitar/")
        self.client.force_login(self.beto)
        for r, codigo in (("/panel/", 403), ("/panel/equipo/", 403), ("/trastienda/", 302),
                          (f"/grupo/{self.grupo.slug}/gestionar/", 404)):
            self.assertEqual(self.client.get(r).status_code, codigo, r)

    def test_un_moderador_no_puede_subir_ni_tocar_lo_del_dueno(self):
        self.moderador()
        self.assertEqual(self.nombrar("ana").status_code, 403)
        self.assertEqual(self.client.post(f"/panel/equipo/{self.jefa.pk}/quitar/").status_code, 403)
        for quien in (self.jefa, self.beto):
            self.assertEqual(self.client.post(f"/panel/bloquear/{quien.pk}/").status_code, 404)
        for r in (f"cuentas/usuario/{self.beto.pk}/change/", "cuentas/usuario/", "cuentas/usuario/add/", "auth/group/",
                  "anuncios/anuncio/", f"catalogo/novela/{self.n.pk}/delete/", f"catalogo/grupo/{self.grupo.pk}/delete/"):
            self.assertEqual(self.client.get("/trastienda/" + r).status_code, 403, r)
            self.assertEqual(self.client.post("/trastienda/" + r, {"is_superuser": "on"}).status_code, 403, r)
        r = self.client.get("/panel/equipo/")
        self.assertNotContains(r, "Sumar a alguien")
        self.client.post("/cuenta/borrar/", {"clave": "clave-larga-2", "password": "clave-larga-2"})
        self.assertTrue(Usuario.objects.filter(pk=self.beto.pk).exists())
        self.jefa.refresh_from_db()
        self.assertTrue(self.jefa.is_superuser and self.jefa.is_active)
        self.client.force_login(self.jefa)
        self.assertEqual(self.client.post(f"/panel/equipo/{self.jefa.pk}/quitar/").status_code, 404)

    def test_registro_y_dos_a_la_vez(self):
        self.moderador()
        caps = [Lanzamiento.objects.create(novela=self.n, capitulo=c, url="https://example.com/x", revision="pendiente",
                                           enviado_por=self.ana) for c in range(10, 15)]
        self.assertContains(self.client.get("/panel/"), "primer envío")
        d = {"id": [c.pk for c in caps], "accion": "publicado"}
        self.assertContains(self.client.post("/panel/revisar/capitulo/", d, follow=True), "Publicados: 5")
        self.client.force_login(self.jefa)
        r = self.client.post("/panel/revisar/capitulo/", {**d, "accion": "rechazado"}, follow=True)
        self.assertContains(r, "ya lo había revisado")
        self.assertEqual(Lanzamiento.objects.filter(revision="publicado", capitulo__gte=10).count(), 5)
        r = self.client.get("/panel/equipo/?de=beto")
        self.assertContains(r, "publicó 5 capítulos")
        self.assertContains(r, f"/trastienda/catalogo/lanzamiento/{caps[0].pk}/change/")
        self.assertContains(self.client.get("/panel/equipo/"), "nombró moderador a beto")
        s = SolicitudGrupo.objects.create(grupo=self.grupo, usuario=self.ana)
        for dicho in ("ya lleva", "ya lo había revisado"):
            self.assertContains(self.client.post(f"/panel/solicitud/{s.pk}/", {"accion": "aceptar"}, follow=True), dicho)
        self.assertContains(self.client.get("/panel/equipo/"), "dio a ana la cuenta de")
        self.assertEqual(self.client.post("/panel/revisar/novela/", {"id": 1, "accion": "retirar"}).status_code, 404)

    def test_solo_marca_lo_fiable(self):
        self.grupo.web = "https://linterna.net"
        self.grupo.save()
        for i in range(3):
            Lanzamiento.objects.create(novela=self.n, capitulo=50 + i, url="https://x.example.com/", enviado_por=self.ana)
        for c, url, quien in ((60, "https://linterna.net/60", self.ana), (61, "https://linterna.net/61", None),
                              (62, "https://copias.com/62", self.ana), (63, "https://linterna.net/63", self.beto)):
            Lanzamiento.objects.create(novela=self.n, grupo=self.grupo, capitulo=c, url=url, enviado_por=quien,
                                       revision="pendiente")
        self.client.force_login(self.jefa)
        r = self.client.get("/panel/")
        self.assertEqual([(int(c.capitulo), c.fiable) for c in r.context["capitulos"]],
                         [(60, True), (61, True), (62, False), (63, False)])
        self.assertContains(r, "No va a la web del grupo", count=1)

    def test_registro_de_la_trastienda(self):
        self.moderador()
        self.client.post("/trastienda/catalogo/novela/", {"action": "rechazar", "_selected_action": self.n.pk})
        self.client.post("/trastienda/catalogo/genero/add/", {"nombre": "Terror cósmico"})
        self.client.post(f"/grupo/{self.grupo.slug}/gestionar/revisar/", {"id": self.caps[0].pk, "accion": "retirar"})
        r = self.client.get("/panel/equipo/")
        for texto in ("rechazó", "añadió", "Terror cósmico", "hizo cambios en la cuenta de"):
            self.assertContains(r, texto)

    def test_bloquear(self):
        for i in range(2):
            Novela.objects.create(titulo=f"Spam {i}", sinopsis="x", revision="pendiente", enviado_por=self.ana)
        resena = Resena.objects.create(novela=self.n, usuario=self.ana, nota=1, texto="spam " * 10)
        otra = self.client_class()
        otra.force_login(self.ana)
        self.assertNotContains(otra.get("/cuenta/lector/beto/"), "Bloquear esta cuenta")
        self.assertEqual(otra.post(f"/panel/bloquear/{self.beto.pk}/").status_code, 403)
        self.moderador()
        self.assertContains(self.client.get("/cuenta/lector/ana/"), "Bloquear esta cuenta")
        r = self.client.post(f"/panel/bloquear/{self.ana.pk}/", {"resenas": "1"}, follow=True)
        self.assertContains(r, "Envíos pendientes rechazados: 2")
        self.assertContains(r, "Cuentas bloqueadas")
        resena.refresh_from_db()
        self.assertTrue(resena.oculta)
        self.assertEqual(otra.get("/cuenta/estante/").status_code, 302)  # la sesión abierta deja de valer
        self.client.post(f"/panel/bloquear/{self.ana.pk}/", {"accion": "desbloquear"})
        self.assertTrue(Usuario.objects.get(pk=self.ana.pk).is_active)

    def test_confianza(self):
        for i in range(10):
            Lanzamiento.objects.create(novela=self.n, capitulo=100 + i, url="https://example.com/x", enviado_por=self.ana)
            Lanzamiento.objects.create(novela=self.n, capitulo=200 + i, url="https://example.com/x", enviado_por=self.beto,
                                       revision="rechazado" if i > 7 else "publicado")
        self.client.force_login(self.jefa)
        r = self.client.get("/panel/equipo/")
        self.assertEqual([u.username for u in r.context["candidatos"]], ["ana"])
        self.nombrar("ana", "confianza")
        self.ana.refresh_from_db()
        self.assertTrue(self.ana.confiable and not self.ana.is_staff)
        r = self.client.get("/panel/equipo/")
        self.assertEqual((r.context["candidatos"], list(r.context["de_confianza"])), ([], [self.ana]))
        self.client.post(f"/panel/equipo/{self.ana.pk}/quitar/", {"papel": "confianza"})
        self.ana.refresh_from_db()
        self.assertFalse(self.ana.confiable)


class Peticiones(Base):
    def setUp(self):
        super().setUp()
        self.p = Novela.objects.create(titulo="La cartera", sinopsis="Cartas.")

    def pedir(self, quien, novela=None):
        self.client.force_login(quien)
        return self.client.post(reverse("pedir", args=[(novela or self.p).slug]), follow=True)

    def pedidos(self):
        self.p.refresh_from_db()
        return self.p.pedidos

    def test_votar_y_quitar(self):
        self.assertEqual(self.client.get("/peticiones/").status_code, 200)
        self.assertContains(self.client.get(self.p.get_absolute_url()), "Nadie la traduce todavía")
        self.assertEqual(self.client.post(reverse("pedir", args=[self.p.slug])).status_code, 302)
        self.assertEqual(self.pedidos(), 0)
        self.assertContains(self.pedir(self.ana), "La pide 1 lector")
        self.pedir(self.beto)
        self.assertEqual(self.pedidos(), 2)
        self.assertEqual(list(self.client.get("/peticiones/").context["pagina"]), [self.p])
        self.pedir(self.beto)
        self.assertEqual(self.pedidos(), 1)
        self.ana.delete()
        self.assertEqual(self.pedidos(), 0)

    def test_solo_lo_que_nadie_traduce(self):
        self.assertContains(self.pedir(self.ana, self.n), "No hace falta pedirla")
        en_espanol = Novela.objects.create(titulo="Nuestra", sinopsis="x", origen="es")
        oculta = Novela.objects.create(titulo="Sin revisar", sinopsis="x", revision="pendiente")
        self.pedir(self.ana, en_espanol)
        self.assertEqual(self.pedir(self.ana, oculta).status_code, 404)
        self.assertFalse(Peticion.objects.exists())
        busca = lambda: set(Novela.objects.se_buscan())  # noqa: E731
        self.assertEqual(busca(), {self.p})
        t = Traduccion.objects.create(grupo=self.grupo, novela=self.n, estado="dejada")
        self.assertEqual(busca(), {self.p, self.n})
        self.assertContains(self.client.get(self.n.get_absolute_url()), "se quedó a medias")
        for estado in ("pausa", "licenciada", "activa"):
            t.estado = estado
            t.save()
            self.assertEqual(busca(), {self.p}, estado)
        t.estado = "dejada"
        t.save()
        otro = Grupo.objects.create(nombre="Otro")
        Lanzamiento.objects.create(novela=self.n, grupo=otro, capitulo=4, url="https://o.example.com/4")
        self.assertEqual(busca(), {self.p})

    def test_se_cumple_y_avisa_una_vez(self):
        self.pedir(self.ana)
        for c in (1, 2):
            Lanzamiento.objects.create(novela=self.p, grupo=self.grupo, capitulo=c, url=f"https://l.example.com/{c}")
        self.assertIn("Ya se traduce «La cartera», que pedías: Linterna publicó c1.", self.ana.notificaciones.get().texto)
        self.assertEqual(self.pedidos(), 0)
        self.assertContains(self.client.get("/peticiones/?ver=conseguidas"), "La pidió 1 lector")
        self.assertNotContains(self.client.get("/peticiones/"), "La cartera")
        Traduccion.objects.create(grupo=self.grupo, novela=self.p, estado="dejada")  # y si la dejan, se puede volver a pedir
        self.pedir(self.ana)
        self.assertEqual((self.pedidos(), Peticion.objects.count()), (1, 1))
        Lanzamiento.objects.create(novela=self.p, grupo=self.grupo, capitulo=3, url="https://l.example.com/3")
        self.assertEqual((self.pedidos(), Traduccion.objects.get().estado), (0, "activa"))

    def test_si_se_retira_vuelven_los_votos(self):
        self.pedir(self.ana)
        lan = Lanzamiento.objects.create(novela=self.p, capitulo=1, url="https://malo.example.com/1")
        otro = Lanzamiento.objects.create(novela=self.p, capitulo=2, url="https://malo.example.com/2")
        lan.revision = "rechazado"
        lan.save()
        self.assertEqual(self.pedidos(), 0)  # queda otro capítulo
        otro.delete()
        self.assertEqual(self.pedidos(), 1)
        self.assertNotContains(self.client.get("/peticiones/?ver=conseguidas"), "La cartera")
        self.assertContains(self.client.get("/peticiones/"), "La cartera")
        self.p.delete()

    def test_repetida_lleva_a_la_que_hay(self):
        self.client.force_login(self.ana)
        self.assertContains(self.client.post("/enviar/novela/?pedir=1", {"titulo": "la CARTERA"}),
                            f'Ya la tenemos: <a href="{self.p.get_absolute_url()}">La cartera</a>')
        self.assertNotContains(self.client.get("/explorar/?q=cartera&caps=5"), "No encontramos")
        self.assertContains(self.client.get("/explorar/?q=nohaytal"), "No encontramos «nohaytal»")

    def test_un_capitulo_pendiente_no_la_cumple(self):
        self.pedir(self.ana)
        lan = Lanzamiento.objects.create(novela=self.p, capitulo=1, url="https://l.example.com/1", revision="pendiente")
        self.assertEqual(self.pedidos(), 1)
        lan = Lanzamiento.objects.get(pk=lan.pk)
        lan.revision = "publicado"
        lan.save()
        self.assertEqual(self.pedidos(), 0)

    def test_varios_de_golpe_la_cumplen(self):
        self.pedir(self.ana)
        self.client.force_login(self.jefa)
        self.client.post(reverse("proponer_capitulo", args=[self.p.slug]), {
            "grupo": self.grupo.pk, "capitulo": 1, "hasta": 9, "url": "https://l.example.com/{n}"})
        self.assertEqual((self.pedidos(), self.p.num_lanzamientos), (0, 9))

    def test_el_grupo_la_prepara(self):
        Miembro.objects.create(grupo=self.grupo, usuario=self.beto)
        self.pedir(self.ana)
        r = f"/grupo/{self.grupo.slug}/gestionar/preparar/{self.p.slug}/"
        self.assertEqual(self.client.post(r).status_code, 404)  # ana no es del grupo
        self.client.force_login(self.beto)
        g = f"/grupo/{self.grupo.slug}/gestionar/"
        self.assertContains(self.client.get(g), "Lo que más piden los lectores")
        for accion in ("", "dejar", ""):
            self.client.post(r, {"accion": accion})
        self.assertEqual(self.ana.notificaciones.count(), 1)
        self.assertIn("va a traducir", self.ana.notificaciones.get().texto)
        self.assertContains(self.client.get(g), "En preparación")
        for ruta in ("/peticiones/", self.p.get_absolute_url()):
            self.assertContains(self.client.get(ruta), "Linterna la está preparando")
        self.assertContains(self.client.get(f"/grupo/{self.grupo.slug}/"), "En preparación")
        self.client.post(f"/grupo/{self.grupo.slug}/gestionar/preparar/{self.n.slug}/")  # ya se traduce
        self.assertEqual(Traduccion.objects.count(), 1)
        Traduccion.objects.update(actualizado=timezone.now() - timedelta(days=61))
        self.assertNotContains(self.client.get("/peticiones/"), "preparando")
        Lanzamiento.objects.create(novela=self.p, grupo=self.grupo, capitulo=1, url="https://l.example.com/1")
        self.assertEqual(Traduccion.objects.get().estado, "activa")

    def test_pedir_una_que_no_esta(self):
        self.client.force_login(self.ana)
        self.assertContains(self.client.get("/explorar/?q=Mar%26 rojo"), "?pedir=1&amp;titulo=Mar%26%20rojo")
        r = self.client.get("/enviar/novela/?pedir=1&titulo=Mar rojo")
        self.assertContains(r, 'value="Mar rojo"')
        self.client.post("/enviar/novela/?pedir=1", {
            "titulo": "Mar rojo", "nombres_autores": "Lin", "sinopsis": "Un mar.", "tipo": "web", "origen": "zh",
            "estado": "curso", "generos": [Genero.objects.create(nombre="Mar").pk], "pido": "on"})
        n = Novela.objects.get(titulo="Mar rojo")
        self.assertEqual((n.revision, n.pedidos), ("pendiente", 1))
        self.assertNotContains(self.client.get("/peticiones/"), "Mar rojo")
        n = Novela.objects.get(pk=n.pk)
        n.revision = "publicado"
        n.save()
        self.assertContains(self.client.get("/peticiones/"), "Mar rojo")


class Discord(Base):
    URL = "https://discord.com/api/webhooks/123456789012345678/" + "aB3_-" * 13

    def setUp(self):
        super().setUp()
        self.canal = Canal.objects.create(url=self.URL)

    def salen(self, codigo=204):
        """Vacía la cola y devuelve lo que se mandó, tras pasarlo por las reglas de Discord."""
        with mock.patch.object(discord, "_enviar", return_value=codigo) as m:
            discord.enviar_todo()
        for _, mensaje in (c.args for c in m.call_args_list):
            fichas = mensaje["embeds"]
            self.assertTrue(0 < len(fichas) <= 10)
            self.assertEqual(len({f["url"] for f in fichas}), len(fichas))  # con enlace repetido, esconde uno
            self.assertLessEqual(sum(len(f["title"]) + len(f["description"]) + len(f.get("author", {}).get("name", ""))
                                     for f in fichas), 6000)
        return [c.args for c in m.call_args_list]

    def nuevo(self, c, novela=None, **mas):
        return Lanzamiento.objects.create(
            novela=novela or self.n, grupo=mas.pop("grupo", self.grupo), capitulo=c, url="https://l.example.com/", **mas)

    def test_junta_los_de_una_novela(self):
        for c in range(4, 16):
            self.nuevo(c)
        (url, mensaje), = self.salen()
        ficha, = mensaje["embeds"]
        self.assertEqual((url, ficha["title"], ficha["author"]["name"]), (self.URL, "Corazón de sal", "Linterna"))
        self.assertIn("12 capítulos nuevos", ficha["description"])
        self.assertIn("[c15](http", ficha["description"])
        self.assertEqual(self.salen(), [])

    def test_que_no_se_anuncia(self):
        adulta = Novela.objects.create(titulo="Rojo", sinopsis="x", adulta=True)
        espera = Novela.objects.create(titulo="Espera", sinopsis="x", revision="pendiente")
        self.nuevo(5, adulta), self.nuevo(5, espera), self.nuevo(5, revision="pendiente")
        self.nuevo(6, en_novedades=False), self.nuevo(7, fecha=timezone.now() - timedelta(days=9))
        self.assertEqual(self.salen(), [])
        lan = self.nuevo(8)
        lan.revision = "rechazado"
        lan.save()
        self.assertEqual(self.salen(), [])
        self.nuevo(9, fecha=timezone.now() + timedelta(hours=1))
        self.assertEqual((self.salen(), PorAnunciar.objects.count()), ([], 1))  # programado: espera su hora
        with override_settings(CLAVE_PRIVADA="x"):
            self.nuevo(10)
            self.assertEqual(self.salen(), [])
        self.assertEqual(PorAnunciar.objects.count(), 1)
        Canal.objects.update(adultas=True)
        self.nuevo(11, adulta)
        self.assertEqual(self.salen()[0][1]["embeds"][0]["title"], "Rojo")

    def test_al_aprobarse_si(self):
        espera = Novela.objects.create(titulo="Espera", sinopsis="x", revision="pendiente")
        self.nuevo(1, espera), self.nuevo(2, espera)
        espera = Novela.objects.get(pk=espera.pk)
        espera.revision = "publicado"
        espera.save()
        lan = Lanzamiento.objects.get(pk=self.nuevo(5, revision="pendiente").pk)
        lan.revision = "publicado"
        lan.save()
        self.assertEqual(len(self.salen()[0][1]["embeds"]), 2)
        for revision in ("rechazado", "publicado"):  # retirar y recuperar no es una novedad
            lan.revision = revision
            lan.save()
        self.assertEqual(self.salen(), [])

    def test_titulos_con_trampa(self):
        n = Novela.objects.create(titulo="@everyone " + "x" * 240, sinopsis="x")
        self.nuevo(1, n, detalle="](https://malo.com) @here")
        ficha = self.salen()[0][1]["embeds"][0]
        self.assertNotIn("](https://malo", ficha["description"])
        for i in range(25):
            self.nuevo(1, Novela.objects.create(titulo=f"{i} " + "y" * 240, sinopsis="x"))
        mensajes = self.salen()
        self.assertEqual(sum(len(m["embeds"]) for _, m in mensajes), 25)
        otro = Grupo.objects.create(nombre="Otro")
        self.nuevo(2, n), self.nuevo(2, n, grupo=otro)
        self.assertEqual(len(self.salen()[0][1]["embeds"]), 2)

    def test_si_discord_falla(self):
        self.nuevo(4)
        for codigo in (0, 429, 500):
            self.salen(codigo)
            self.assertEqual(PorAnunciar.objects.count(), 1, codigo)
        suyo = Canal.objects.create(grupo=self.grupo, url=self.URL)
        self.nuevo(6)
        self.assertEqual(len(self.salen(0)), 1)  # si está caído, no se prueba canal por canal
        suyo.delete()
        self.salen(404)
        self.canal.refresh_from_db()
        self.assertEqual((self.canal.activo, PorAnunciar.objects.count()), (False, 0))
        self.assertIn("ya no existe", self.canal.fallo)
        self.nuevo(5)
        self.assertEqual(self.salen(), [])

    def test_lo_viejo_no_se_anuncia(self):
        self.nuevo(4)
        PorAnunciar.objects.update(creado=timezone.now() - timedelta(days=2))
        Lanzamiento.objects.filter(capitulo=4).update(fecha=timezone.now() - timedelta(days=2))
        self.assertEqual(self.salen(), [])
        self.assertFalse(PorAnunciar.objects.exists())

    def test_cada_grupo_el_suyo(self):
        self.canal.grupo = self.grupo
        self.canal.save()
        self.nuevo(4, grupo=Grupo.objects.create(nombre="Otro"))
        self.assertEqual(self.salen(), [])
        self.nuevo(5)
        self.assertEqual(len(self.salen()), 1)

    def test_conectar(self):
        Canal.objects.all().delete()
        Miembro.objects.create(grupo=self.grupo, usuario=self.ana, responsable=True)
        Miembro.objects.create(grupo=self.grupo, usuario=self.beto)
        g = f"/grupo/{self.grupo.slug}/gestionar/discord/"
        d = {"discord": "conectar", "url": self.URL.replace("discord.com", "ptb.discord.com") + "/"}
        with mock.patch.object(discord, "_enviar", return_value=204) as m:
            for quien, ruta, codigo in ((self.ana, "/panel/discord/", 403), (self.beto, g, 404), (self.ana, g, 302),
                                        (self.jefa, "/panel/discord/", 302)):
                self.client.force_login(quien)
                self.assertEqual(self.client.post(ruta, d).status_code, codigo)
            self.assertEqual({c.args[0] for c in m.call_args_list}, {self.URL})
            m.reset_mock()
            for mala in ("https://malo.com/api/webhooks/123456789012345678/" + "a" * 68, "http://127.0.0.1/",
                         "https://discord.com@malo.com/api/webhooks/123456789012345678/" + "a" * 68,
                         self.URL + "/../../x", self.URL + "?x=1", "https://discord.com/invite/abc"):
                self.assertContains(self.client.post("/panel/discord/", {**d, "url": mala}), "No es la dirección")
            m.assert_not_called()
        self.assertEqual(Canal.objects.count(), 2)
        r = self.client.get("/panel/discord/")
        self.assertContains(r, "Conectado.")
        self.assertNotContains(r, "aB3_-")  # la dirección es una llave: no se enseña
        with mock.patch.object(discord, "_enviar", return_value=404):
            self.assertContains(self.client.post("/panel/discord/", d), "Discord no la reconoce")
        self.assertEqual(Canal.objects.count(), 2)
        self.client.post("/panel/discord/", {"discord": "quitar"})
        self.assertEqual(Canal.objects.get().grupo, self.grupo)
