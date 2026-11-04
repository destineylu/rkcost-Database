from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    """A price may be published on one confirmation by someone other than the submitter."""

    dependencies = [('core', '0022_frameworkcontrolproposal_frameworkcontroldecision')]

    operations = [
        migrations.AlterField(
            model_name='pricepublication', name='review_2',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='second_publications', to='core.reviewdecision'),
        ),
    ]
