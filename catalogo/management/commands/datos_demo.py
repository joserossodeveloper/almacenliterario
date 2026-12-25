"""Llena una base de datos de desarrollo con novelas, grupos y lectores inventados."""
import random
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from catalogo.models import (
    ClicDia, EnLista, Etiqueta, Genero, Grupo, Lanzamiento, Lista, Miembro, Novela, Persona, Peticion,
    Relacion,    Resena, Traduccion, Visita,
)
from catalogo.servicios import recalcular_lanzamientos
from cuentas.models import Entrada, Usuario

# título, otro título, autor, origen, tipo, estado, géneros, etiquetas, sinopsis
NOVELAS = [
    ("El herrero que forjaba tormentas", "The Smith Who Forged Storms", "Bai Luoshan", "zh", "web", "curso", "Cultivo,Fantasía,Aventura", "artesano,protagonista paciente", "Shen Tie no tiene talento para cultivar, pero en su fragua los rayos se quedan a dormir. Cuando una secta le encarga una espada imposible, descubre que el metal recuerda a todos sus dueños."),
    ("La bibliotecaria del piso noventa", "Librarian of the 90th Floor", "Han Seorin", "ko", "web", "curso", "Sistema y videojuegos,Fantasía,Misterio", "torre,libros,protagonista femenina", "Todos suben la torre para luchar. Yoon Ara subió para devolver un libro y se quedó atrapada en la única planta sin monstruos. O eso dice el catálogo."),
    ("Té con el demonio del valle", "", "Mori Aki", "ja", "ligera", "completa", "Recuentos de la vida,Comedia,Sobrenatural", "cocina,vida lenta", "Una vendedora de té se equivoca de camino y monta su puesto a la puerta de un demonio jubilado. Él solo quería silencio. Ella solo quería clientes."),
    ("Mi rival renació antes que yo", "My Rival Regressed First", "Kang Doyun", "ko", "web", "curso", "Acción,Drama,Sistema y videojuegos", "regresión,rivales", "Volvió diez años atrás con un plan perfecto. El problema: su peor enemigo volvió once."),
    ("La concubina que llevaba las cuentas", "The Consort Keeps the Ledgers", "Lin Qiuyue", "zh", "web", "completa", "Histórico,Romance,Drama", "corte imperial,protagonista femenina,reencarnación", "Una auditora despierta en el harén de un imperio en quiebra. No le interesa el emperador: le interesa saber quién falsificó las cuentas del grano."),
    ("Cartografía de los muertos", "", "Inés Valcárcel", "es", "web", "curso", "Horror,Misterio", "mapas,pueblo pequeño", "En Valdeniebla cada mapa nuevo borra una casa. La cartógrafa municipal acaba de encontrar la suya en un plano de 1911."),
    ("Regla número siete: no mires al sol", "Rule Seven", "Ou Yangzhi", "zh", "web", "curso", "Horror,Sistema y videojuegos,Psicológico", "reglas,supervivencia", "Un edificio, doce inquilinos y una hoja con diez reglas. La séptima la añadió alguien a mano."),
    ("El último turno del ferri estelar", "Last Shift on the Star Ferry", "Tomás Arrieta", "es", "publicada", "completa", "Ciencia ficción,Drama", "espacio,tripulación", "Treinta años cruzando la misma ruta entre dos lunas. En el viaje de su jubilación, la capitana recoge a una pasajera que ya subió a bordo hace veinte."),
    ("Lanzador zurdo de la prefectura perdida", "", "Kisaragi Sho", "ja", "ligera", "pausa", "Deportes,Vida escolar,Comedia", "béisbol,equipo débil", "Al club de béisbol del instituto Nanase le quedan ocho jugadores y un mes. El noveno lanza con la zurda, llega tarde y no conoce las reglas."),
    ("Cien maneras de no casarse con un duque", "100 Ways Not to Marry a Duke", "Seo Mirae", "ko", "web", "completa", "Romance,Comedia,Fantasía", "nobleza,contrato,protagonista femenina", "La villana de la novela muere en la boda. Solución evidente: que no haya boda. El duque, por desgracia, encuentra encantadores todos sus sabotajes."),
    ("La secta de los discípulos expulsados", "Sect of the Expelled", "Bai Luoshan", "zh", "web", "curso", "Cultivo,Comedia,Artes marciales", "maestro y discípulos,secta débil", "Nadie quiere a los que echan de las grandes sectas. El viejo Gu los admite a todos, siempre que sepan cocinar."),
    ("Autómata de lluvia", "Rain Automaton", "Fujino Rei", "ja", "ligera", "curso", "Ciencia ficción,Romance,Mechas", "androides,posguerra", "Terminada la guerra, una unidad de combate busca trabajo reparando tejados. Bajo la lluvia, su firmware todavía recuerda un nombre."),
    ("El detective que hablaba con relojes", "", "Clara Montiel", "es", "web", "curso", "Misterio,Sobrenatural,Histórico", "detective,poder extraño", "Buenos Aires, 1923. Los relojes de Eusebio Prado nunca mienten, pero siempre exageran, y uno acaba de confesar un asesinato."),
    ("Guardián de la puerta de sal", "Keeper of the Salt Gate", "Noh Jiseok", "ko", "web", "curso", "Fantasía,Acción,Tragedia", "mazmorras,sacrificio", "La puerta se abre una vez por generación. Alguien tiene que quedarse del otro lado para volver a cerrarla."),
    ("Emperatriz de las flores de hierro", "Iron Blossom Empress", "Lin Qiuyue", "zh", "web", "pausa", "Histórico,Acción,Romance", "corte imperial,guerra,protagonista femenina", "La casaron para sellar una paz. Doce años después, la general del sur lleva corona, armadura y una lista de nombres."),
    ("Compañeras de cuarto en el fin del mundo", "", "Aoyama Nene", "ja", "ligera", "curso", "GL,Recuentos de la vida,Ciencia ficción", "posapocalíptico,vida lenta", "Quedan dos personas en la ciudad y una sola lavadora que funciona. Hay que organizar los turnos."),
]
GRUPOS = ["Linterna de Papel", "Tinta Nocturna", "Los del Tejado", "Traducciones Brújula", "Café a las Tres"]
LECTORES = ["demo_marea", "demo_tomo7", "demo_olmo", "demo_ventisca", "demo_kiosco", "demo_ambar"]
OPINIONES = [
    "Empieza despacio, pero a partir del segundo arco no pude soltarla. Los secundarios tienen vida propia y la traducción se lee con naturalidad.",
    "La idea es estupenda y el humor funciona. Le sobra algún combate en la parte central, aunque el cierre de cada arco compensa.",
    "Me gustó más el mundo que el protagonista. Aun así, cada capítulo deja una pregunta nueva y siempre acabo leyendo el siguiente.",
]


SIN_TRADUCIR = [
    ("La cartera del monte Gris", "The Grey Mountain Courier", "zh",
     "Reparte cartas entre sectas que se odian y tiene una regla: no leerlas. Hasta que una va dirigida a ella."),
    ("Manual para criar un eclipse", "How to Raise an Eclipse", "ko",
     "Encuentra un huevo negro en el tejado. Lo que sale se come la luz de las lámparas y la llama mamá."),
    ("El último examen del dormitorio 9", "Dorm Nine's Final Exam", "ja",
     "Cada noche desaparece un alumno y nadie más lo recuerda. Ella lleva una lista escondida en el zapato."),
]


class Command(BaseCommand):
    help = __doc__

    @transaction.atomic
    def handle(self, **_):
        if not settings.DEBUG:
            raise CommandError("Solo con DEBUG=1: son datos inventados, no los mezcles con los reales.")
        if Novela.objects.exists():
            raise CommandError("Ya hay novelas. Usa una base de datos vacía.")
        azar, ahora = random.Random(7), timezone.now()
        generos = {g.nombre: g for g in Genero.objects.all()}
        grupos = [Grupo.objects.create(nombre=n, web="https://example.com/",
                                       descripcion="Grupo inventado para la demostración.") for n in GRUPOS]
        lectores = []
        for nombre in LECTORES:
            u = Usuario(username=nombre, email=f"{nombre}@example.com")
            u.set_unusable_password()
            u.save()
            lectores.append(u)
        novelas = []
        for i, (tit, otro, autor, origen, tipo, estado, gs, es, sin) in enumerate(NOVELAS):
            n = Novela.objects.create(
                titulo=tit, otros_titulos=otro, origen=origen, tipo=tipo, estado=estado, sinopsis=sin,
                anio=azar.randint(2015, 2025), traduccion_completa=estado == "completa" and i % 2 == 0)
            n.autores.add(Persona.objects.get_or_create(nombre=autor)[0])
            n.generos.set([generos[g] for g in gs.split(",")])
            n.etiquetas.set([Etiqueta.objects.get_or_create(nombre=e)[0] for e in es.split(",")])
            total, grupo = azar.randint(12, 70), azar.choice(grupos)
            fecha = ahora - timedelta(hours=azar.randint(1, 60))
            caps = []
            for c in range(total, 0, -1):
                caps.append(Lanzamiento(
                    novela=n, capitulo=c, volumen=(c - 1) // 10 + 1 if tipo == "ligera" else None,
                    grupo=grupo if c > 8 else grupos[i % len(grupos)], fecha=fecha,
                    url=f"https://example.com/{n.slug}/{c}"))
                fecha -= timedelta(hours=azar.randint(14, 90))
            Lanzamiento.objects.bulk_create(caps)
            recalcular_lanzamientos(n.pk)
            Visita.objects.bulk_create([
                Visita(novela=n, dia=(ahora - timedelta(days=d)).date(), total=azar.randint(5, 90))
                for d in range(30)])
            for u in azar.sample(lectores, azar.randint(2, 6)):
                nota = azar.choice([3, 4, 4, 5, 5, None])
                Entrada.objects.create(usuario=u, novela=n, nota=nota, capitulo=azar.randint(1, total),
                                       estado=azar.choice(["leyendo", "leyendo", "pendiente", "terminada"]))
                if nota and azar.random() < .4:
                    Resena.objects.create(usuario=u, novela=n, nota=nota, capitulo=azar.randint(1, total),
                                          texto=azar.choice(OPINIONES))
            novelas.append(n)
        Relacion.objects.create(origen=novelas[0], destino=novelas[10], tipo="universo")
        Relacion.objects.create(origen=novelas[10], destino=novelas[0], tipo="universo")
        for tit, desc, ids in [
            ("Para leer con lluvia", "Tranquilas, un poco tristes y con té de por medio.", [2, 11, 15, 7]),
            ("Protagonistas que piensan antes de pegar", "Planes, cuentas y paciencia.", [4, 1, 9, 0]),
            ("Miedo del bueno", "Sin sustos baratos.", [5, 6, 12]),
        ]:
            l = Lista.objects.create(usuario=azar.choice(lectores), titulo=tit, descripcion=desc)
            for i in ids:
                EnLista.objects.create(lista=l, novela=novelas[i])
        # Novelas que nadie traduce todavía, con votos.
        for i, (tit, original, origen, sinopsis) in enumerate(SIN_TRADUCIR):
            n = Novela.objects.create(titulo=tit, otros_titulos=original, origen=origen, sinopsis=sinopsis)
            n.generos.set(azar.sample(list(Genero.objects.all()), 3))
            for u in lectores[i:]:
                Peticion.objects.create(usuario=u, novela=n)
        Traduccion.objects.create(grupo=grupos[1], novela=Novela.objects.get(titulo=SIN_TRADUCIR[1][0]), estado="prevista")
        # Un grupo con cuenta, para ver cómo se lleva.
        Miembro.objects.create(grupo=grupos[0], usuario=lectores[0], responsable=True)
        suyas = [n for n in novelas if n.lanzamientos.filter(grupo=grupos[0]).exists()]
        ClicDia.objects.bulk_create([
            ClicDia(grupo=grupos[0], novela=n, dia=(ahora - timedelta(days=d)).date(), total=azar.randint(2, 40))
            for n in suyas for d in range(80)])
        for n in suyas:
            Lanzamiento.objects.filter(grupo=grupos[0], novela=n).update(clics=azar.randint(120, 260))
        if len(suyas) > 1:
            Traduccion.objects.create(grupo=grupos[0], novela=suyas[1], estado="pausa")
        self.stdout.write(self.style.SUCCESS(f"{len(novelas)} novelas inventadas."))
