# admin.py
from django.contrib import admin
from django.contrib.admin.helpers import ActionForm
from django import forms
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.urls import reverse
from django.utils import timezone
from django.db.models import Sum
from .models import AnneeScolaire, TarifFrais, FraisScolaire, Paiement, TypeFrais, ModePaiement, StatutPaiement, Trimestre, CodeJeton
from sub_app.eleves.models import Classe, Eleve


class PaiementActionForm(ActionForm):
    """Champ utilisé par les actions de masse de l'administration des paiements."""

    date_paiement_groupee = forms.DateField(
        required=False,
        label="Nouvelle date de paiement",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
@admin.register(AnneeScolaire)
class AnneeScolaireAdmin(admin.ModelAdmin):
    list_display = ['annee', 'date_debut', 'date_fin', 'est_active', 'statut']
    list_filter = ['est_active', 'date_debut']
    search_fields = ['annee']
    list_editable = ['est_active']
    actions = ['activer_annee', 'desactiver_annee']
    
    fieldsets = (
        ('Information générale', {
            'fields': ('annee', 'est_active')
        }),
        ('Période scolaire', {
            'fields': ('date_debut', 'date_fin'),
        }),
    )
    
    def statut(self, obj):
        today = timezone.now().date()
        if obj.est_active:
            if obj.date_debut <= today <= obj.date_fin:
                return mark_safe('<span style="color: green; font-weight: bold;">✓ En cours</span>')
            elif today < obj.date_debut:
                return mark_safe('<span style="color: orange;">⏳ À venir</span>')
            else:
                return mark_safe('<span style="color: red;">✗ Terminée</span>')
        return mark_safe('<span style="color: gray;">● Inactive</span>')
    statut.short_description = "Statut"
    
    def activer_annee(self, request, queryset):
        AnneeScolaire.objects.all().update(est_active=False)
        queryset.update(est_active=True)
        self.message_user(request, f"{queryset.count()} année(s) scolaire(s) activée(s)")
    activer_annee.short_description = "Activer l'année scolaire (désactive les autres)"
    
    def desactiver_annee(self, request, queryset):
        queryset.update(est_active=False)
        self.message_user(request, f"{queryset.count()} année(s) scolaire(s) désactivée(s)")
    desactiver_annee.short_description = "Désactiver l'année scolaire"


@admin.register(TypeFrais)
class TypeFraisAdmin(admin.ModelAdmin):
    list_display = ['code', 'libelle', 'est_actif']
    list_filter = ['est_actif']
    search_fields = ['code', 'libelle']
    list_editable = ['libelle', 'est_actif']


@admin.register(ModePaiement)
class ModePaiementAdmin(admin.ModelAdmin):
    list_display = ['code', 'libelle', 'est_actif']
    list_filter = ['est_actif']
    search_fields = ['code', 'libelle']
    list_editable = ['libelle', 'est_actif']


@admin.register(StatutPaiement)
class StatutPaiementAdmin(admin.ModelAdmin):
    list_display = ['code', 'libelle', 'est_actif']
    list_filter = ['est_actif']
    search_fields = ['code', 'libelle']
    list_editable = ['libelle', 'est_actif']


@admin.register(Trimestre)
class TrimestreAdmin(admin.ModelAdmin):
    list_display = ['numero', 'libelle', 'est_actif']
    list_filter = ['est_actif']
    search_fields = ['libelle']
    list_editable = ['libelle', 'est_actif']


class TarifFraisAdminForm(forms.ModelForm):
    """Expose une seule liste de classes et derive les champs techniques du tarif."""
    classe = forms.ModelChoiceField(queryset=Classe.objects.none(), label='Classe')

    class Meta:
        model = TarifFrais
        fields = ('annee_scolaire', 'classe', 'trimestre', 'type_frais', 'montant')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['classe'].queryset = Classe.objects.select_related(
            'niveau', 'classe_maternel', 'classe_primaire', 'classe_humanite', 'section'
        ).order_by('niveau__libelle', 'id')
        tarif = self.instance
        if not tarif.pk:
            return
        classes = self.fields['classe'].queryset.filter(niveau_id=tarif.niveau_id)
        if tarif.classe_maternel_id:
            classes = classes.filter(classe_maternel_id=tarif.classe_maternel_id)
        elif tarif.classe_primaire:
            classes = classes.filter(classe_primaire_id=tarif.classe_primaire)
        elif tarif.classe_humanite:
            classes = classes.filter(classe_humanite_id=tarif.classe_humanite)
            if tarif.option_humanite:
                classes = classes.filter(section_id=tarif.option_humanite)
        self.initial['classe'] = classes.first()

    def clean(self):
        cleaned_data = super().clean()
        classe = cleaned_data.get('classe')
        if not classe:
            return cleaned_data
        self.instance.niveau = classe.niveau
        self.instance.classe_maternel = classe.classe_maternel
        self.instance.classe_primaire = classe.classe_primaire_id
        self.instance.classe_humanite = classe.classe_humanite_id
        self.instance.option_humanite = classe.section_id
        return cleaned_data


@admin.register(TarifFrais)
class TarifFraisAdmin(admin.ModelAdmin):
    form = TarifFraisAdminForm
    list_display = ['niveau', 'classe_display', 'trimestre', 'type_frais', 'montant_formate', 'annee_scolaire', 'montant']
    list_filter = ['niveau', 'trimestre', 'type_frais', 'annee_scolaire']
    search_fields = ['classe_maternel__libelle', 'classe_primaire', 'classe_humanite', 'option_humanite']
    list_editable = ['montant']
    list_per_page = 20
    
    fieldsets = (
        ('Année scolaire', {
            'fields': ('annee_scolaire',)
        }),
        ('Classe', {
            'fields': ('classe',),
            'description': 'Choisissez la classe : le niveau et la section sont renseignes automatiquement.',
        }),
        ('Frais', {
            'fields': ('trimestre', 'type_frais', 'montant'),
        }),
    )
    
    def classe_display(self, obj):
        if obj.niveau_id == 'maternel' and obj.classe_maternel:
            return obj.classe_maternel
        elif obj.niveau_id == 'primaire' and obj.classe_primaire:
            return obj.classe_primaire
        elif obj.niveau_id == 'humanite' and obj.classe_humanite:
            if obj.option_humanite:
                return f"{obj.classe_humanite} ({obj.option_humanite})"
            return obj.classe_humanite
        return "-"
    classe_display.short_description = "Classe"
    
    def montant_formate(self, obj):
        return f"{obj.montant:,.0f} FC"
    montant_formate.short_description = "Montant"
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('annee_scolaire', 'type_frais', 'niveau', 'classe_maternel', 'trimestre')


class PaiementInline(admin.TabularInline):
    model = Paiement
    extra = 0
    fields = ['reference', 'montant_paye', 'date_paiement', 'mode_paiement', 'statut', 'agent']
    readonly_fields = ['reference', 'date_creation', 'date_modification']
    show_change_link = True
    can_delete = True
    classes = ['collapse']
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('agent', 'mode_paiement', 'statut')


@admin.register(FraisScolaire)
class FraisScolaireAdmin(admin.ModelAdmin):
    list_display = ['eleve_display', 'classe_eleve', 'annee_scolaire', 'trimestre', 
                    'type_frais', 'montant_total_formate', 'statut_paiement_badge', 
                    'solde_restant_formate', 'pourcentage_paiement']
    list_filter = ['annee_scolaire', 'trimestre', 'type_frais']
    search_fields = ['eleve__nom', 'eleve__prenom', 'eleve__matricule', 'description']
    list_select_related = ['eleve', 'annee_scolaire']
    readonly_fields = ['date_creation', 'date_modification']
    inlines = [PaiementInline]
    actions = ['verifier_paiements']
    list_per_page = 25
    
    fieldsets = (
        ('Informations élève', {
            'fields': ('eleve', 'annee_scolaire')
        }),
        ('Détails du frais', {
            'fields': ('trimestre', 'type_frais', 'montant_total', 'description'),
        }),
        ('Informations système', {
            'fields': ('date_creation', 'date_modification'),
            'classes': ('collapse',)
        }),
    )
    
    def eleve_display(self, obj):
        return f"{obj.eleve.nom} {obj.eleve.post_nom} {obj.eleve.prenom}"
    eleve_display.short_description = "Élève"
    eleve_display.admin_order_field = 'eleve__nom'
    
    def classe_eleve(self, obj):
        return obj.eleve.classe
    classe_eleve.short_description = "Classe"
    classe_eleve.admin_order_field = 'eleve__classe'
    
    def montant_total_formate(self, obj):
        return f"{obj.montant_total:,.0f} FC"
    montant_total_formate.short_description = "Montant total"
    
    def total_paye(self, obj):
        total = obj.paiements.filter(statut_id='valide').aggregate(total=Sum('montant_paye'))['total'] or 0
        return total
    
    def solde_restant(self, obj):
        return obj.montant_total - self.total_paye(obj)
    
    def montant_total_formate(self, obj):
        return f"{obj.montant_total:,.0f} FC"
    montant_total_formate.short_description = "Montant total"
    
    def solde_restant_formate(self, obj):
        solde = self.solde_restant(obj)
        if solde <= 0:
            return mark_safe('<span style="color: green;">✓ 0 FC</span>')
        return mark_safe(f'<span style="color: red;">⚠ {solde:,.0f} FC</span>')
    solde_restant_formate.short_description = "Solde restant"
    
    def statut_paiement_badge(self, obj):
        total_paye = self.total_paye(obj)
        if total_paye == 0:
            return mark_safe('<span style="background-color: red; color: white; padding: 3px 8px; border-radius: 3px;">✗ Non payé</span>')
        elif total_paye >= obj.montant_total:
            return mark_safe('<span style="background-color: green; color: white; padding: 3px 8px; border-radius: 3px;">✓ Payé</span>')
        else:
            return mark_safe('<span style="background-color: orange; color: white; padding: 3px 8px; border-radius: 3px;">⚠ Partiel</span>')
    statut_paiement_badge.short_description = "Statut"
    
    def pourcentage_paiement(self, obj):
        if obj.montant_total > 0:
            pourcentage = (self.total_paye(obj) / obj.montant_total) * 100
            color = '#4CAF50' if pourcentage >= 100 else '#FF9800' if pourcentage > 0 else '#F44336'
            return mark_safe(f'''
                <div style="background-color: #f0f0f0; border-radius: 10px; overflow: hidden; width: 100px;">
                    <div style="background-color: {color}; width: {min(pourcentage, 100)}%; height: 20px; text-align: center; color: white; line-height: 20px;">
                        {pourcentage:.0f}%
                    </div>
                </div>
            ''')
        return "0%"
    pourcentage_paiement.short_description = "Progression"
    
    def verifier_paiements(self, request, queryset):
        count = 0
        for frais in queryset:
            if self.solde_restant(frais) <= 0:
                count += 1
        self.message_user(request, f"{count} frais sont entièrement payés")
    verifier_paiements.short_description = "Vérifier les frais payés"
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('eleve', 'annee_scolaire', 'type_frais', 'trimestre').prefetch_related('paiements')


@admin.register(CodeJeton)
class CodeJetonAdmin(admin.ModelAdmin):
    list_display = ['code_court', 'description', 'niveau', 'classe', 'type_frais', 'annee_scolaire', 'trimestre', 'est_actif', 'statut_utilisation', 'date_creation', 'date_expiration']
    list_filter = ['est_actif', 'annee_scolaire', 'trimestre', 'type_frais', 'classe', 'niveau']
    search_fields = ['code', 'description']
    list_editable = ['est_actif']
    list_per_page = 25
    readonly_fields = ['code', 'annee_scolaire', 'date_creation', 'date_utilisation', 'cree_par', 'utilise_par']
    actions = ['desactiver_jetons', 'activer_jetons']
    
    fieldsets = (
        ('Code du jeton', {
            'fields': ('code', 'description')
        }),
        ('Périmètre d\'accès', {
            'fields': ('niveau', 'classe', 'type_frais', 'annee_scolaire', 'trimestre'),
            'description': 'Définissez les données auxquelles ce jeton donne accès. Laissez vide pour un accès général.'
        }),
        ('Validité', {
            'fields': ('est_actif', 'date_expiration')
        }),
        ('Traçabilité', {
            'fields': ('cree_par', 'utilise_par', 'date_creation', 'date_utilisation'),
            'classes': ('collapse',)
        }),
    )
    
    def code_court(self, obj):
        return obj.code[:8] + '...' if obj.code else '-'
    code_court.short_description = "Code"
    
    def statut_utilisation(self, obj):
        if obj.date_utilisation:
            return mark_safe(f'<span style="color: #6b7a89;">● Utilisé le {obj.date_utilisation.strftime("%d/%m/%Y %H:%M")}</span>')
        return mark_safe('<span style="color: green;">● Non utilisé</span>')
    statut_utilisation.short_description = "Utilisation"
    
    def desactiver_jetons(self, request, queryset):
        updated = queryset.update(est_actif=False)
        self.message_user(request, f"{updated} jeton(s) désactivé(s)")
    desactiver_jetons.short_description = "Désactiver les jetons sélectionnés"
    
    def activer_jetons(self, request, queryset):
        updated = queryset.update(est_actif=True)
        self.message_user(request, f"{updated} jeton(s) activé(s)")
    activer_jetons.short_description = "Activer les jetons sélectionnés"
    
    def save_model(self, request, obj, form, change):
        if not obj.cree_par:
            obj.cree_par = request.user
        # Forcer l'annee scolaire active
        from .models import AnneeScolaire
        annee_active = AnneeScolaire.objects.filter(est_active=True).first()
        if annee_active:
            obj.annee_scolaire = annee_active
        super().save_model(request, obj, form, change)
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('niveau', 'classe', 'type_frais', 'annee_scolaire', 'trimestre', 'cree_par', 'utilise_par')


@admin.register(Paiement)
class PaiementAdmin(admin.ModelAdmin):
    list_display = ['reference', 'eleve_display', 'frais_info', 'montant_paye_formate', 
                   'date_paiement', 'mode_paiement', 'statut_badge', 'agent', 'date_creation']
    list_filter = ['statut', 'mode_paiement', 'date_paiement', 'agent']
    search_fields = ['reference', 'eleve__nom', 'eleve__prenom', 'eleve__matricule', 'description']
    readonly_fields = ['reference', 'date_creation', 'date_modification']
    list_select_related = ['eleve', 'frais', 'agent']
    list_editable = ['date_paiement']
    list_per_page = 30
    date_hierarchy = 'date_paiement'
    action_form = PaiementActionForm
    
    fieldsets = (
        ('Information du reçu', {
            'fields': ('reference', 'statut')
        }),
        ('Élève et frais', {
            'fields': ('eleve', 'frais')
        }),
        ('Détails du paiement', {
            'fields': ('montant_paye', 'date_paiement', 'mode_paiement', 'description'),
        }),
        ('Agent et système', {
            'fields': ('agent', 'date_creation', 'date_modification'),
            'classes': ('collapse',)
        }),
    )
    
    def eleve_display(self, obj):
        return f"{obj.eleve.nom} {obj.eleve.post_nom} {obj.eleve.prenom}"
    eleve_display.short_description = "Élève"
    eleve_display.admin_order_field = 'eleve__nom'
    
    def frais_info(self, obj):
        if obj.frais:
            trimestre = obj.frais.get_trimestre_display()
            type_frais = obj.frais.type_frais
            montant_total = obj.frais.montant_total
            return f"{trimestre} - {type_frais} (Total: {montant_total:,.0f} FC)"
        return "-"
    frais_info.short_description = "Frais concerné"
    
    def montant_paye_formate(self, obj):
        return f"{obj.montant_paye:,.0f} FC"
    montant_paye_formate.short_description = "Montant payé"
    
    def statut_badge(self, obj):
        if obj.statut_id == 'valide':
            return mark_safe('<span style="background-color: green; color: white; padding: 3px 8px; border-radius: 3px;">✓ Validé</span>')
        elif obj.statut_id == 'annule':
            return mark_safe('<span style="background-color: red; color: white; padding: 3px 8px; border-radius: 3px;">✗ Annulé</span>')
        elif obj.statut_id == 'en_attente':
            return mark_safe('<span style="background-color: orange; color: white; padding: 3px 8px; border-radius: 3px;">⏳ En attente</span>')
        return obj.statut
    statut_badge.short_description = "Statut"
    
    actions = ['modifier_date_paiement', 'valider_paiements', 'annuler_paiements']

    def modifier_date_paiement(self, request, queryset):
        form = self.action_form(request.POST)
        if not form.is_valid() or not form.cleaned_data['date_paiement_groupee']:
            self.message_user(
                request,
                "Choisissez une nouvelle date avant d'appliquer la modification groupée.",
                level='ERROR',
            )
            return

        nouvelle_date = form.cleaned_data['date_paiement_groupee']
        updated = queryset.update(date_paiement=nouvelle_date)
        self.message_user(request, f"{updated} paiement(s) mis à jour avec la date du {nouvelle_date:%d/%m/%Y}.")
    modifier_date_paiement.short_description = "Modifier la date des paiements sélectionnés"
    
    def valider_paiements(self, request, queryset):
        updated = queryset.update(statut_id='valide')
        self.message_user(request, f"{updated} paiement(s) validé(s)")
    valider_paiements.short_description = "Valider les paiements sélectionnés"
    
    def annuler_paiements(self, request, queryset):
        updated = queryset.update(statut_id='annule')
        self.message_user(request, f"{updated} paiement(s) annulé(s)")
    annuler_paiements.short_description = "Annuler les paiements sélectionnés"
    
    def save_model(self, request, obj, form, change):
        if not obj.agent:
            obj.agent = request.user
        super().save_model(request, obj, form, change)
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('eleve', 'frais', 'agent', 'mode_paiement', 'statut')
